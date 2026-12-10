"""Avis clients : publication par un compte client, achat vérifié, synthèse, modération."""

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.catalog.tests.factories import ProductFactory
from apps.orders.choices import OrderStatus
from apps.orders.tests.factories import make_order
from apps.reviews.models import ProductReview, ReviewStatus

pytestmark = pytest.mark.django_db


def _customer(email="awa.kone@exemple.ci", first_name="Awa", last_name="Koné", affiliation="student"):
    client = APIClient()
    body = client.post(
        "/api/v1/auth/register/",
        {
            "email": email,
            "password": "Campus-Yakro-2026",
            "first_name": first_name,
            "last_name": last_name,
            "phone": "07 01 02 03 04",
            "affiliation": affiliation,
        },
        format="json",
    ).json()
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {body['access']}")
    authed.user_id = body["customer"]["id"]
    return authed


@pytest.fixture(autouse=True)
def _publication_immediate(settings):
    """Tests historiques : publication immédiate. La validation avant publication a ses propres tests."""
    settings.REVIEWS_PREMODERATION = False


@pytest.fixture
def product():
    return ProductFactory(slug="polo-inphb")


def _put(client, slug="polo-inphb", **body):
    return client.put(f"/api/v1/me/reviews/{slug}/", body, format="json")


def test_un_client_publie_puis_modifie_son_avis(product):
    awa = _customer()
    created = _put(awa, rating=4, comment="  Bonne qualité, taille un peu grande.  ")
    assert created.status_code == 201
    review = created.json()["review"]
    assert review["rating"] == 4 and review["comment"] == "Bonne qualité, taille un peu grande."
    assert review["status"] == "published" and review["verified_purchase"] is False

    updated = _put(awa, rating=5, comment="Finalement parfait.")
    assert updated.status_code == 200
    assert ProductReview.objects.get().rating == 5  # toujours un seul avis par client et par produit

    public = APIClient().get("/api/v1/products/polo-inphb/reviews/").json()
    assert public["summary"] == {
        "average": 5.0,
        "count": 1,
        "distribution": {"5": 1, "4": 0, "3": 0, "2": 0, "1": 0},
    }
    item = public["results"][0]
    assert item["author_name"] == "Awa K." and item["author_badge"] == "Étudiant(e) INP-HB"
    assert "email" not in item and "customer" not in item


def test_note_obligatoire_entre_1_et_5(product):
    awa = _customer()
    for rating in (0, 6, None):
        response = _put(awa, rating=rating, comment="x")
        assert response.status_code == 400
        assert "rating" in response.json()["error"]["details"]
    assert _put(awa, rating=3, comment="x" * 1001).status_code == 400


def test_anonyme_et_personnel_ne_peuvent_pas_noter(product, admin_api_client):
    assert APIClient().put("/api/v1/me/reviews/polo-inphb/", {"rating": 5}, format="json").status_code == 401
    staff = admin_api_client("ADMIN_GENERAL")
    assert staff.put("/api/v1/me/reviews/polo-inphb/", {"rating": 5}, format="json").status_code in (401, 403)
    assert not ProductReview.objects.exists()


def test_achat_verifie_si_le_produit_a_ete_recu(product):
    from django.contrib.auth import get_user_model

    awa = _customer()
    user = get_user_model().objects.get(pk=awa.user_id)
    variant = product.variants.first()
    make_order([(variant, 1, None)], customer=user, status=OrderStatus.PREPARING)
    assert awa.get("/api/v1/me/reviews/polo-inphb/").json() == {"review": None, "verified_purchase": False}

    now = timezone.now()
    make_order(
        [(variant, 1, None)], customer=user, status=OrderStatus.COLLECTED, ready_at=now, collected_at=now
    )
    assert awa.get("/api/v1/me/reviews/polo-inphb/").json()["verified_purchase"] is True
    assert _put(awa, rating=5).json()["review"]["verified_purchase"] is True


def test_note_moyenne_sur_les_cartes_produit(product):
    _put(_customer(), rating=5)
    _put(_customer(email="koffi@exemple.ci", first_name="Koffi", last_name="Yao"), rating=2)
    ProductFactory(slug="autre")

    listing = {p["slug"]: p["rating"] for p in APIClient().get("/api/v1/products/").json()["results"]}
    assert listing["polo-inphb"] == {"average": 3.5, "count": 2}
    assert listing["autre"] == {"average": None, "count": 0}
    detail = APIClient().get("/api/v1/products/polo-inphb/").json()
    assert detail["rating"] == {"average": 3.5, "count": 2}


def test_tri_et_filtre_par_note(product):
    _put(_customer(), rating=5)
    _put(_customer(email="koffi@exemple.ci", first_name="Koffi", last_name="Yao"), rating=1)
    worst = APIClient().get("/api/v1/products/polo-inphb/reviews/?ordering=worst").json()["results"]
    assert [r["rating"] for r in worst] == [1, 5]
    only_five = APIClient().get("/api/v1/products/polo-inphb/reviews/?rating=5").json()
    assert only_five["count"] == 1 and only_five["summary"]["count"] == 2


def test_moderation_masquer_repondre_et_journal(product, admin_api_client):
    awa = _customer()
    _put(awa, rating=1, comment="Insulte")
    review = ProductReview.objects.get()
    moderator = admin_api_client("ADMIN_GENERAL")

    assert moderator.get("/api/v1/admin/reviews/?max_rating=2&replied=false").json()["count"] == 1
    listing = moderator.get("/api/v1/admin/reviews/?status=published").json()
    assert listing["stats"] == {"pending": 0, "published": 1, "hidden": 0, "unanswered_low": 1}
    assert listing["results"][0]["customer"]["email"] == "awa.kone@exemple.ci"

    no_reason = moderator.patch(f"/api/v1/admin/reviews/{review.id}/", {"status": "hidden"}, format="json")
    assert no_reason.status_code == 400

    hidden = moderator.patch(
        f"/api/v1/admin/reviews/{review.id}/",
        {"status": "hidden", "moderation_reason": "Propos injurieux", "reply": "Merci de nous écrire."},
        format="json",
    )
    assert hidden.status_code == 200 and hidden.json()["status"] == "hidden"
    assert AuditLog.objects.filter(action="review.moderate").exists()

    public = APIClient().get("/api/v1/products/polo-inphb/reviews/").json()
    assert public["count"] == 0 and public["summary"]["count"] == 0
    mine = awa.get("/api/v1/me/reviews/").json()[0]
    assert mine["status"] == "hidden" and mine["moderation_reason"] == "Propos injurieux"
    assert mine["reply"]["text"] == "Merci de nous écrire."

    # Modifier un avis masqué ne le republie pas.
    _put(awa, rating=2, comment="Corrigé")
    assert ProductReview.objects.get().status == ReviewStatus.HIDDEN

    moderator.patch(f"/api/v1/admin/reviews/{review.id}/", {"status": "published"}, format="json")
    review.refresh_from_db()
    assert review.status == ReviewStatus.PUBLISHED and review.moderation_reason == ""


def test_moderation_reservee_aux_roles_autorises(product, admin_api_client):
    assert admin_api_client("GESTIONNAIRE_COMMANDES").get("/api/v1/admin/reviews/").status_code == 403
    assert admin_api_client("ADMIN_GENERAL").get("/api/v1/admin/reviews/").status_code == 200


def test_suppression_de_l_avis_et_du_compte(product):
    awa = _customer()
    _put(awa, rating=4)
    assert awa.delete("/api/v1/me/reviews/polo-inphb/").status_code == 204
    assert not ProductReview.objects.exists()

    _put(awa, rating=4)
    export = awa.post("/api/v1/me/data-export/").json()["export"]
    assert export["reviews"][0]["rating"] == 4
    awa.post("/api/v1/me/delete-account/", {"password": "Campus-Yakro-2026"}, format="json")
    assert not ProductReview.objects.exists()


def test_produit_bientot_disponible_non_notable():
    ProductFactory(slug="bientot", is_coming_soon=True)
    assert _put(_customer(), slug="bientot", rating=5).status_code == 400


@override_settings(REVIEWS_ENABLED=False)
def test_fonction_fermee(product):
    assert APIClient().get("/api/v1/products/polo-inphb/reviews/").status_code == 404
    assert APIClient().get("/api/v1/app/config/").json()["features"]["reviews"] is False


def test_validation_avant_publication(product, admin_api_client, settings):
    settings.REVIEWS_PREMODERATION = True
    awa = _customer()
    created = _put(awa, rating=5, comment="Très beau polo.")
    assert created.json()["review"]["status"] == "pending"
    assert APIClient().get("/api/v1/app/config/").json()["features"]["reviews_premoderation"] is True

    # Invisible du public (liste, synthèse, cartes produit) tant que la Boutique n'a pas validé.
    public = APIClient().get("/api/v1/products/polo-inphb/reviews/").json()
    assert public["count"] == 0 and public["summary"]["count"] == 0
    assert APIClient().get("/api/v1/products/polo-inphb/").json()["rating"] == {"average": None, "count": 0}

    moderator = admin_api_client("ADMIN_GENERAL")
    queue = moderator.get("/api/v1/admin/reviews/?status=pending").json()
    assert queue["count"] == 1 and queue["stats"]["pending"] == 1
    review = ProductReview.objects.get()
    assert (
        moderator.patch(
            f"/api/v1/admin/reviews/{review.id}/", {"status": "pending"}, format="json"
        ).status_code
        == 400
    )
    moderator.patch(f"/api/v1/admin/reviews/{review.id}/", {"status": "published"}, format="json")
    assert APIClient().get("/api/v1/products/polo-inphb/reviews/").json()["count"] == 1

    # Un texte modifié repasse en attente ; un enregistrement identique ne change rien.
    _put(awa, rating=5, comment="Très beau polo.")
    assert ProductReview.objects.get().status == ReviewStatus.PUBLISHED
    _put(awa, rating=1, comment="Autre chose")
    assert ProductReview.objects.get().status == ReviewStatus.PENDING
    assert APIClient().get("/api/v1/products/polo-inphb/reviews/").json()["count"] == 0


def test_refus_d_un_avis_en_attente(product, admin_api_client, settings):
    settings.REVIEWS_PREMODERATION = True
    awa = _customer()
    _put(awa, rating=1, comment="Hors sujet")
    review = ProductReview.objects.get()
    refused = admin_api_client("ADMIN_GENERAL").patch(
        f"/api/v1/admin/reviews/{review.id}/",
        {"status": "hidden", "moderation_reason": "Hors sujet"},
        format="json",
    )
    assert refused.status_code == 200
    mine = awa.get("/api/v1/me/reviews/").json()[0]
    assert mine["status"] == "hidden" and mine["status_label"] == "Non publié"
    # Corrigé par l'auteur : soumis à nouveau à validation, l'ancien motif est effacé.
    _put(awa, rating=3, comment="Correct, sans plus.")
    review.refresh_from_db()
    assert review.status == ReviewStatus.PENDING and review.moderation_reason == ""


def test_filtre_boutique_par_note(product):
    _put(_customer(), rating=5)
    _put(_customer(email="koffi@exemple.ci", first_name="Koffi", last_name="Yao"), rating=3)  # moyenne 4
    other = ProductFactory(slug="moyen")
    _put(_customer(email="fatou@exemple.ci", first_name="Fatou"), slug="moyen", rating=2)
    ProductFactory(slug="sans-avis")

    def slugs(query):
        return [p["slug"] for p in APIClient().get(f"/api/v1/products/?{query}").json()["results"]]

    assert slugs("min_rating=4") == ["polo-inphb"]
    assert set(slugs("min_rating=2")) == {"polo-inphb", "moyen"}
    assert slugs("ordering=-rating")[:2] == ["polo-inphb", other.slug]
    assert slugs("ordering=-rating")[-1] == "sans-avis"
    assert APIClient().get("/api/v1/products/?min_rating=6").status_code == 400
