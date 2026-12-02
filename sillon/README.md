# Sillon

Gestionnaire de vinyles auto-hébergé, pensé pour le téléphone : savoir en magasin si j'ai déjà un disque, tenir une wishlist, noter le prix payé et suivre la cote Discogs.

Design : piste A « Bac de nuit » (fond sombre, pochettes en avant, verdict en aplat de couleur).

## Fonctions (V1)

- **Collection et envies** : grille de pochettes, recherche instantanée « Je l'ai ? ».
- **Scan** du code-barres avec la caméra (ou saisie du code), recherche texte (artiste, titre, n° de catalogue).
- **Verdict plein écran** : *Tu l'as déjà* (même pressage), *Tu as cet album* (autre pressage), *Dans ta wishlist*, *Tu ne l'as pas*.
- **Ajout en quatre gestes** : scanner, choisir le pressage, saisir prix, état (M, NM, VG+…) et lieu, valider. Un disque de la wishlist acheté passe automatiquement dans la collection.
- **Cote Discogs** selon l'état du disque, plus bas prix en vente, historique ; mise à jour chaque nuit à 4 h.
- **Bilan** : nombre de disques, valeur, total payé, plus-value, disques les plus cotés.
- **Import** de la collection et de la wantlist Discogs.
- **Connexion par passkey** (Face ID / empreinte), session de 180 jours, mot de passe de secours, blocage après 5 essais ratés.
- **Hors-ligne** : la collection reste consultable sans réseau (sous-sol de disquaire).
- **Application installable** (PWA) sur l'écran d'accueil du téléphone.
- **Version ordinateur** (écran de 900 px et plus) : menu latéral, grille large, **vue tableau triable** (titre, artiste, année, état, payé, cote, plus-value, date d'ajout), fiches et ajout sur deux colonnes, raccourci `/` pour chercher.
- **Douchette USB** : sur ordinateur, *Ajouter un disque → Recherche*, puis scanner : un code tout en chiffres est traité comme un code-barres.
- **Export CSV** (Réglages → Sauvegarde), lisible dans Excel ou Numbers.

## Architecture

Un seul conteneur (image d'environ 270 Mo, environ 80 Mo de RAM) : FastAPI + SQLite, interface en JavaScript sans étape de build. Les données (base + pochettes) sont dans `/volume1/docker/sillon/data`. Aucun service payant : seul Discogs (gratuit) est appelé.

```
app/        API (main.py), Discogs (discogs.py), logique (services.py), auth (auth.py), base (db.py)
static/     interface mobile, service worker, icônes, lecteur de code-barres (zxing)
tests/      tests de l'API avec un faux Discogs
```

## Installation sur le NAS

### 1. Préparer Discogs (une fois)

1. Créer un token : <https://www.discogs.com/settings/developers> → *Generate new token*.
2. Pour avoir la cote **par état** : remplir les paramètres vendeur sur <https://www.discogs.com/settings/seller> (pays, devise **EUR**). Ça n'oblige pas à vendre quoi que ce soit. Sans ça, Sillon affiche seulement le plus bas prix en vente.

### 2. Lancer le conteneur

En SSH sur le NAS, depuis le clone de ce dépôt :

```bash
cd homelab/sillon
cp .env.example .env
nano .env                      # remplir SILLON_ORIGIN, SILLON_PASSWORD, DISCOGS_TOKEN, SILLON_API_KEY
sudo mkdir -p /volume1/docker/sillon/data
sudo docker compose up -d --build
```

Ou dans **Container Manager → Projet → Créer**, en pointant sur le dossier `sillon` (le fichier `.env` doit exister).

Vérifier : `curl http://192.168.1.10:8096/healthz` → `{"status":"ok"}`.

### 3. HTTPS (obligatoire pour la caméra et les passkeys)

Avec **Nginx Proxy Manager** → *Proxy Hosts* → *Add Proxy Host* :

| Champ | Valeur |
| --- | --- |
| Domain Names | `vinyles.maxsandman.synology.me` |
| Scheme / Forward Hostname / Port | `http` / `192.168.1.10` / `8096` |
| Block Common Exploits | oui |
| SSL | *Request a new SSL Certificate*, *Force SSL*, *HTTP/2* |

`SILLON_ORIGIN` dans `.env` doit être **exactement** l'URL ouverte sur le téléphone (ici `https://vinyles.maxsandman.synology.me`), sinon les passkeys sont refusées.

Ne pas rediriger le port 8096 depuis la box : seul le proxy HTTPS doit être exposé.

### 4. Premier lancement sur le téléphone

1. Ouvrir l'URL, se connecter avec le mot de passe.
2. **Réglages → Ajouter une passkey sur cet appareil** : ensuite, connexion par Face ID.
3. **Réglages → Importer depuis Discogs → Collection** (puis *Wantlist*).
4. Installer l'app : Safari → *Partager* → *Sur l'écran d'accueil* (Android : menu → *Installer l'application*).
5. Pour les disques absents de Discogs : *Scan → Recherche*, puis scanner les autres en rafale.

### 5. Tuile Homepage

La tuile est déclarée dans `homepage/config/services.yaml` (groupe *Perso*). Ajouter la variable au conteneur Homepage :

```
HOMEPAGE_VAR_SILLON_KEY=<la même valeur que SILLON_API_KEY>
```

### 6. Sauvegarde et mise à jour

- Inclure `/volume1/docker/sillon/data` dans Hyper Backup.
- Mise à jour : `git pull && sudo docker compose up -d --build`.

## Développement

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
SILLON_DATA_DIR=./data SILLON_PASSWORD=dev SILLON_COOKIE_SECURE=false DISCOGS_TOKEN=... uvicorn app.main:app --port 8096
```

`http://localhost:8096` compte comme une origine sécurisée : caméra et passkeys y fonctionnent.

## Limites connues

- La cote « vendue » (médiane des ventes réelles) visible sur le site Discogs n'est pas fournie par l'API : Sillon utilise les prix suggérés par état et le plus bas prix en vente.
- Discogs limite à 60 requêtes par minute : la mise à jour des cotes prend environ 2 s par disque.
- La reconnaissance de pochettes et la lecture du numéro de catalogue par photo arrivent en V2.
