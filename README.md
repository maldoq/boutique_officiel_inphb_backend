# backend_boutique_officiel_inphb

API Django REST unique de la **Boutique INP-HB** (« FORMER – INNOVER – PRODUIRE »), consommée par le site
public Angular, l'espace d'administration Angular, l'application mobile Flutter et Django Admin (secours).

> Squelette — ce README est complété au fil des étapes (version complète à l'étape 19).

## Stack

Python 3.12+ · Django 5.2 LTS · Django REST Framework · PostgreSQL 16 · JWT (simplejwt) · drf-spectacular

## Démarrage local

Prérequis : Python 3.12 ou plus, Git. PostgreSQL 16 (via Docker Desktop ou installé localement) est la base
cible ; SQLite est accepté pour un démarrage local (voir « Limites connues »).

```bash
cp .env.example .env            # puis renseigner DJANGO_SECRET_KEY (et DATABASE_URL si SQLite)
docker compose up -d db         # PostgreSQL 16 (facultatif si SQLite)
python -m venv .venv
# Windows : .venv\Scripts\activate   —   Linux/macOS : source .venv/bin/activate
pip install -r requirements/dev.txt
python manage.py migrate
python manage.py runserver 0.0.0.0:8000
```

Rôles et premier compte administrateur :

```bash
python manage.py setup_roles        # crée les 4 rôles (relançable sans risque)
python manage.py createsuperuser    # premier compte, puis attribuer les rôles dans /django-admin/
```

Les comptes créés depuis Django Admin reçoivent un mot de passe temporaire : toute route métier de
l'admin renvoie `403 password_change_required` tant qu'il n'a pas été changé via
`POST /api/v1/admin/auth/change-password/`.

Catalogue de démonstration (données FICTIVES, repris de la démo Angular) : 3 catégories, 12 produits,
29 variantes avec stock initial historisé, 15 photos, 4 boxes (dont une inactive) et 9 QR générés par le
serveur. Relançable sans doublon, refusé hors DEBUG :

```bash
python manage.py load_demo_catalog            # --dry-run pour simuler
python manage.py load_demo_reviews            # clients et avis de démonstration (DEBUG uniquement)
```

Rôles : Administrateur général (réunit les anciens rôles Responsable boutique, Marketing et Statistiques
et audit, dont les comptes sont repris par la migration `accounts.0002`), Catalogue et stocks, Commandes et
retraits, Livreur.

Traçabilité (qui fait quoi dans l'administration) : connexions, produits, photos, prix, stocks, commandes,
livraisons, boxes, QR, avis, comptes et paramètres sont tracés dans `AuditLog`. Consultation :
`GET /api/v1/admin/audit/` (`audit.view` ; filtres `actor`, `module`, `search`, `date_from`, `date_to`),
réservée aux actions du personnel, et `/django-admin/audit/auditlog/` en lecture seule. Les entrées sont inaltérables et aucune valeur secrète n'y est écrite.

Stock : il ne change que par les services de `apps.inventory` (historique `StockMovement` inaltérable,
ajustement dans Django Admin via « Ajuster le stock » sur la fiche produit). Vérifier la cohérence
stock / historique : `python manage.py check_stock` (code de sortie non nul en cas d'écart).

Générer une clé secrète :
`python -c "import secrets; print(secrets.token_urlsafe(50))"`

## Réglages

| Module                  | Usage                                                                  |
|-------------------------|------------------------------------------------------------------------|
| `config.settings.dev`   | développement (défaut de `manage.py`) : DEBUG, e-mails en console      |
| `config.settings.test`  | tests (`pytest`) : fonctionne sans `.env`, throttling désactivé        |
| `config.settings.prod`  | production (défaut de WSGI/ASGI) : HTTPS, HSTS, WhiteNoise, logs JSON |

## URL utiles

- Swagger : <http://localhost:8000/api/docs/> — schéma OpenAPI : <http://localhost:8000/api/schema/>
- Django Admin (secours technique) : <http://localhost:8000/django-admin/>
- API : `http://localhost:8000/api/v1/` (admin métier : `/api/v1/admin/`)
- État du service : <http://localhost:8000/api/v1/health/> — configuration mobile/web :
  <http://localhost:8000/api/v1/app/config/>

Catalogue public : `/api/v1/categories/`, `/api/v1/products/` (filtres `search`, `category`,
`min_price`, `max_price`, `availability`, `featured`, `ordering`), `/api/v1/products/{slug}/` et
`/api/v1/products/{slug}/related/`. Les URL d'images sont absolues : derrière Nginx, transmettre
`proxy_set_header Host $host;` et `proxy_set_header X-Forwarded-Proto $scheme;` (URL en https).

Admin catalogue et stock (JWT + capacités) : `/api/v1/admin/categories/`, `/api/v1/admin/products/`
(création avec `variants[]` et `initial_stock`, filtres `search`, `category`, `is_active`,
`availability`, `low_stock`), `…/products/{id}/variants/`, `…/products/{id}/images/` (+ `reorder/`),
`/api/v1/admin/variants/{id}/`, `/api/v1/admin/product-images/{id}/`,
`/api/v1/admin/variants/{id}/stock-adjustments/`, `/api/v1/admin/stock/movements/`,
`/api/v1/admin/stock/alerts/`. Suppression possible uniquement sans historique (sinon 409
`resource_in_use` : désactiver).

Boxes et QR codes : chaque box a son propre QR, créé avec elle, qui ouvre la boutique ; chaque article
exposé a le sien, qui ouvre sa fiche. Ils sont gérés dans `/django-admin/boxes/` (création, désactivation, régénération,
réaffectation, toutes auditées). Un QR imprimé encode `PUBLIC_WEB_BASE_URL/q/<code>` ; le site et
l'application appellent ensuite `GET /api/v1/qr/{code}/resolve/` (404 `qr_not_found`, 410
`qr_inactive`). **Avant toute impression**, `PUBLIC_WEB_BASE_URL` doit être le domaine public en https :
`python manage.py check --deploy` le signale (`core.W001`). Limites de débit réglables
(`THROTTLE_ANON`, `THROTTLE_QR_RESOLVE`, `THROTTLE_QR_RESOLVE_IP`) : sur le campus, de nombreux
visiteurs partagent la même IP publique.

En local (`http://localhost:4200`), un QR s'ouvre sur le poste ou avec le scanner de l'application mobile,
pas avec l'appareil photo d'un téléphone : « localhost » y désigne le téléphone.

Admin boxes et QR (JWT + `boxes.view` / `boxes.manage`) : `/api/v1/admin/boxes/` (+ `{id}/qr-codes/`),
`/api/v1/admin/qr-codes/` (+ `{id}/deactivate/`, `activate/`, `regenerate/`, `reassign/`, `history/`)
et `/api/v1/admin/qr-codes/{id}/image/?format=png|svg&size=600&caption=1`. Les champs `image_png_url`
et `image_svg_url` sont des liens **signés valables 10 min**, utilisables directement dans `<img>` ou un
lien de téléchargement (sans jeton). Un QR inactif ne s'imprime pas (409). Légendes : police
DejaVu Sans (Docker : `fonts-dejavu-core`) ou Arial, réglable par `QR_CAPTION_FONT`.

Mesure des boxes : seuls les scans de QR sont enregistrés, par `GET /api/v1/qr/{code}/resolve/` ; la
navigation des clients ne l'est pas. Le client renvoie `source_qr_code` (objet `attribution` de la
résolution) ; une commande n'est attribuée à une box que si **ce visiteur a réellement scanné ce QR** dans
les `ATTRIBUTION_WINDOW_DAYS` jours (désactivable par `ATTRIBUTION_REQUIRES_SCAN=False`). Le QR d'une box
vaut pour tout article commandé ensuite. Effacer l'ancien suivi de navigation (définitif, scans conservés) :
`python manage.py purge_tracking --client-events` (`--dry-run` pour compter d'abord).
Rétention : planifier chaque jour `python manage.py purge_tracking` (730 jours par défaut,
`--dry-run` pour simuler).

Panier et commande (invité, Click & Collect) : `GET /api/v1/pickup-points/`,
`POST /api/v1/cart/validate/` (prix, stock et totaux serveur, sans rien enregistrer ; `price_changed`
non bloquant), `POST /api/v1/orders/` (201 ; même `Idempotency-Key` et même contenu → 200 avec la même
commande, contenu différent → 409 `idempotency_conflict`). Les prix envoyés par le client sont ignorés,
le stock est réservé à la commande et la commande reste « Non payée » (paiement non connecté). Erreurs :
409 `insufficient_stock` (toutes les variantes en défaut dans `details.items`), 409
`product_unavailable`, 400 `quantity_limit_exceeded` (`MAX_QTY_PER_LINE` par variante, toutes lignes
confondues), 400 `pickup_point_unavailable`, 503 `maintenance_mode`. Un `source_qr_code` non scanné
par le visiteur n'est pas attribué (avertissement `attribution_ignored`). Suivi :
`GET /api/v1/orders/{référence}/` (statut et lignes, nom masqué, sans code de retrait) et
`POST /api/v1/orders/lookup/` (référence + téléphone → code de retrait ; 404 générique, essais limités
par référence : `THROTTLE_ORDER_LOOKUP_REFERENCE`).

Admin commandes (JWT ; lecture `orders.view`, écriture `orders.manage`) : `GET /api/v1/admin/orders/`
(filtres `status`, `payment_status`, `channel`, `pickup_point`, `box`, `search` — référence, nom,
téléphone ou code de retrait —, `date_from`, `date_to` ; `meta.status_counts` par statut),
`GET …/orders/{id}/` (lignes et attribution, historique, `allowed_transitions`), `PATCH …/orders/{id}/`
(note interne seulement), `PATCH …/orders/{id}/status/` (`status`, `note`, `reason` obligatoire pour une
annulation, `pickup_code` obligatoire pour « Retirée »), `POST …/orders/pickup-lookup/` (`code` saisi ou
`payload` du QR de retrait) et `POST …/orders/{id}/verify-pickup/` (`pickup_code`). Transitions :
en attente → en préparation / prête / annulée ; en préparation → prête / annulée ; prête → retirée /
annulée ; retirée et annulée sont définitives (409 `invalid_status_transition`, 400 `invalid_pickup_code`).
Une annulation remet le stock réservé en vente (mouvement « annulation »). Chaque changement est historisé,
audité (`order.status_change`) et émet le signal `order_status_changed` (pour les notifications à venir).

Statistiques (`analytics.view`) : `GET /api/v1/admin/dashboard/summary/` et
`GET /api/v1/admin/analytics/box-performance/` (`group_by=box|box_product`, `box`), période `date_from` /
`date_to` incluse (30 derniers jours par défaut, 366 jours au plus). « Valeur des commandes » = commandes
non annulées ; « CA encaissé » = commandes payées seulement ; un taux non mesurable vaut `null`. Les
définitions de chaque indicateur sont renvoyées dans `definitions`.

Exports Excel et CSV (`analytics.export`, chaque export audité `export.*`), au choix par l'extension :
`.xlsx` (classeur Excel, format par défaut de l'administration : nombres et dates typés, en-tête figé avec
filtres, texte jamais interprété comme formule) ou `.csv` (séparateur « ; », UTF-8 avec BOM, formules
neutralisées). Routes : `/api/v1/admin/exports/orders.xlsx|csv` (+ `orders.view`, mêmes filtres que la
liste), `box-performance.xlsx|csv`, `products.xlsx|csv` (période) et `stock-movements.xlsx|csv`
(+ `stock.view`).

Comptes clients (facultatifs : l'achat invité reste possible, D04 ; désactivables par
`CUSTOMER_ACCOUNTS_ENABLED=False`, annoncé dans `features.customer_accounts`) :
`POST /api/v1/auth/register/`, `login/`, `refresh/` (rotation), `logout/`, `password-reset/` (réponse
identique que le compte existe ou non ; lien envoyé par e-mail vers
`PUBLIC_WEB_BASE_URL/mot-de-passe-oublie/nouveau?uid=…&token=…`, valable `PASSWORD_RESET_TIMEOUT`) et
`password-reset/confirm/`. Espace client (jeton client) : `GET/PATCH /api/v1/me/`, `POST /me/change-password/`,
`GET /me/orders/` et `/me/orders/{référence}/`, `GET /me/purchase-history/`, `GET /me/promo-codes/` (vide :
Phase 2), `POST /me/data-export/` et `POST /me/delete-account/` (mot de passe exigé ; refusé tant qu'une
commande est en cours ; commandes terminées détachées et anonymisées). Une commande passée avec un jeton client
valide est rattachée au compte ; un jeton absent ou expiré ne bloque jamais la commande (invité). Les jetons
client portent `scope=customer` : refusés par l'administration, et un jeton du personnel n'ouvre pas `/me/`.
Admin : `GET /api/v1/admin/customers/` (`search`, `ordering`) et `/admin/customers/{id}/` (`orders.view`).

Livraison (Phase 2, fermée par défaut : `DELIVERY_ENABLED=False`, le site affiche « Bientôt disponible ») :
zones et frais dans `/django-admin/orders/deliveryzone/`, `GET /api/v1/delivery/zones/` (et
`delivery_zones` dans `/app/config/`). Une commande `fulfillment_method=delivery` porte une adresse
(`delivery` : zone, ville, quartier, adresse ou point de repère, instructions) ; les frais de la zone sont
ajoutés par le serveur et une expédition (`Shipment`) est créée. Suivi : `PATCH /api/v1/admin/orders/{id}/shipment/`
(transporteur, numéro et lien de suivi, livreur, date estimée) et `POST …/shipment/events/` (étapes : en
préparation, remis au livreur, en route, en cours de livraison, tentative échouée, livrée, retournée,
annulée). Chaque étape est horodatée, inaltérable, auditée et fait avancer la commande (Expédiée, Livrée,
ou Annulée avec remise en stock) ; « Expédiée » et « Livrée » ne s'atteignent que par ce suivi. Le client
voit le suivi dans `GET /orders/{référence}/` (sans adresse) et avec l'adresse via la recherche par
téléphone ou son compte.

## En-têtes HTTP reconnus (web et mobile)

| En-tête             | Rôle                                                                                     |
|---------------------|------------------------------------------------------------------------------------------|
| `X-Visitor-Id`      | identifiant de visite anonyme (UUID v4) ; généré et renvoyé par le serveur s'il manque   |
| `X-Client-Platform` | `web`, `android` ou `ios` (autre valeur : `unknown`)                                     |
| `X-App-Version`     | version de l'application Flutter (ex. `1.2.0`)                                           |
| `Idempotency-Key`   | sur `POST /api/v1/orders/` : évite les commandes en double lors des ré-essais            |

Toutes les erreurs ont la forme `{"error": {"code", "message", "details"}}`.

## Commandes courantes

| Makefile (Linux/macOS) | Équivalent direct (Windows)                                             |
|------------------------|-------------------------------------------------------------------------|
| `make run`             | `python manage.py runserver 0.0.0.0:8000`                               |
| `make migrate`         | `python manage.py makemigrations --check` puis `python manage.py migrate` |
| `make test`            | `pytest --cov=apps --cov-report=term-missing`                           |
| `make lint`            | `ruff check .` puis `ruff format --check .`                             |
| `make superuser`       | `python manage.py createsuperuser`                                      |
| `make db`              | `docker compose up -d db`                                               |

## Notifications de stock sur les appareils (Web Push)

Alerte immédiate quand un article passe sous son seuil ou tombe en rupture, et deux rappels par jour
(heures réglables dans l'admin, cloche en haut à droite) aux membres du personnel ayant le droit
« Ajuster les stocks » et qui ont activé les notifications sur leur ordinateur.

1. Générer une fois les clés et les copier dans le `.env` du serveur (ne jamais commiter la clé privée) :
   `python manage.py generate_vapid_keys`, et renseigner `VAPID_SUBJECT=mailto:adresse@domaine`.
2. Site servi en **HTTPS** (AutoSSL de cPanel) : les navigateurs refusent les notifications sinon
   (sauf `localhost`).
3. Tâche **Cron cPanel** toutes les 5 minutes (rappels + renvoi des notifications en attente) :
   `*/5 * * * * cd ~/chemin/backend && ~/virtualenv/.../bin/python manage.py notifications_tick`

## Limites connues

- **Base SQLite en développement local** (en attendant PostgreSQL) : toléré par la décision D13. Le
  stock reste sûr (mise à jour par requête conditionnelle « jamais sous 0 »), mais les tests de
  concurrence (`apps/inventory/tests/test_concurrency.py`, `apps/orders/tests/test_concurrency.py`)
  ne s'exécutent qu'avec PostgreSQL.
- Point de retrait initial « Boutique INP-HB Centre » (D09) créé avec son seul nom : **adresse,
  horaires et téléphone à compléter** dans `/django-admin/orders/pickuppoint/` (non communiqués, donc
  non inventés). Ils apparaissent dans `GET /api/v1/pickup-points/` et `GET /api/v1/app/config/`.
- Paiement en ligne non connecté (décision D05).
- MVP non conforme à une mise en production (D11).
- Déconnexion admin : le refresh est révoqué immédiatement, mais un jeton d'accès déjà émis reste
  valable jusqu'à son expiration (30 min max), fonctionnement normal des JWT. Un changement de mot de
  passe, une désactivation ou un retrait du personnel, eux, invalident aussitôt tous les jetons.
- `SECURE_HSTS_PRELOAD` désactivé par défaut : l'inscription à la liste de préchargement HSTS engage
  durablement le domaine et relève d'une décision de l'INP-HB.
#   b o u t i q u e _ o f f i c i e l _ i n p h b _ b a c k e n d  
 