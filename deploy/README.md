# Déploiement sur VPS

Le site tourne sur un VPS (OVHcloud VPS-1, Beauharnois QC, Ubuntu 24.04) dans Docker, derrière
Caddy, qui gère le HTTPS automatiquement. Il ne se met jamais en veille,
contrairement à l'offre gratuite de Streamlit Community Cloud.

```
Internet ──443──▶ Caddy (HTTPS, certificat Let's Encrypt auto)
                    │
                    └──▶ web  (site FastAPI + Jinja2 + HTMX, port 8000 interne)
                         /classic et /classic/* redirigent (301) vers /

web
   ├─ volume sessions/  (données par visiteur, purgées après 48 h)
   ├─ volume logs/
   └─ volume analytics/  (mesure d'audience anonyme, purgée après 90 jours)
```

## Mises à jour : automatiques

Merger une PR sur `main` suffit :

1. la CI (`.github/workflows/ci.yml`) lance ruff et les tests ;
2. **si elle est verte**, `.github/workflows/deploy.yml` se connecte au
   serveur en SSH et lance `deploy/deploy.sh` (récupération de `main`, puis
   reconstruction de l'image et redémarrage) ;
3. le site est à jour 1 à 2 minutes plus tard.

Si la CI est rouge, rien n'est déployé et le site garde la version
précédente. Pour revenir en arrière, il suffit de faire `git revert` de la
PR fautive : le revert est redéployé de la même façon. L'historique des
déploiements se trouve dans l'onglet **Actions** de GitHub. Un déploiement
peut aussi être relancé à la main (« Run workflow » sur *Deploy*).

## Fichiers

| Fichier | Rôle |
|---|---|
| `Dockerfile` | Image du service `web` (Python épinglé, utilisateur non-root, healthcheck `/health`, commande = Uvicorn) |
| `deploy/docker-compose.yml` | `web` + Caddy, healthchecks, redémarrage automatique |
| `deploy/caddy/Caddyfile` | HTTPS + reverse proxy vers `web` ; `/classic*` redirigé vers `/` |
| `deploy/.env.example` | Modèle du `deploy/.env` du serveur (jamais committé) |
| `deploy/setup-server.sh` | Préparation initiale du VPS (une seule fois) |
| `deploy/deploy.sh` | Mise à jour, lancée par la GitHub Action |

## Variables du serveur : `WEB_SECRET_KEY` à créer avant le merge

Le nouveau site signe ses cookies de session avec `WEB_SECRET_KEY`. **Ajoute
`WEB_SECRET_KEY` et `WEB_HTTPS_ONLY=1` dans `/opt/pickmysupplier/deploy/.env`
AVANT de merger** : sans clé, le site en tire une au hasard à chaque
démarrage et déconnecte tous les visiteurs à chaque déploiement.

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

L'ancien service Streamlit (`app`, puis `classic`) n'existe plus ;
`docker compose up --remove-orphans` (déjà dans `deploy.sh`) supprime son
conteneur au premier déploiement.

## Page admin et notifications

Le volume `analytics/` garde la base de mesure d'audience entre deux
déploiements. Pour activer la page `/admin` et les alertes (une seule fois) :

1. Générer le hachage du mot de passe. Le plus simple : sur ton propre
   ordinateur, depuis le dépôt, `python -m web.admin_password`. Alternative
   sur le serveur (l'image contient Python) :
   `docker compose -f deploy/docker-compose.yml exec -it web python -m web.admin_password`.
   La commande affiche `ADMIN_PASSWORD_HASH='scrypt$…'`, entre apostrophes.
2. Éditer `/opt/pickmysupplier/deploy/.env` : coller la ligne affichée **avec
   ses apostrophes** (Compose interprète les `$`), et définir `NTFY_TOPIC` avec
   un sujet long et aléatoire généré sur le serveur :
   `python -c "import secrets; print('pms-' + secrets.token_urlsafe(18))"`.
   `NTFY_URL` (`https://ntfy.sh`) et `ADMIN_TIMEZONE` (`America/Toronto`) ont
   déjà une valeur par défaut.
3. S'abonner à ce sujet dans l'application ntfy du téléphone.
4. Redéployer (`deploy/deploy.sh`).

Sans `ADMIN_PASSWORD_HASH`, toutes les adresses `/admin*` répondent 404 ; sans
`NTFY_TOPIC`, aucune notification n'est envoyée. Les sessions admin sont
révoquées à chaque redémarrage : **après chaque déploiement, se reconnecter**
à `/admin`. Changer le hachage déconnecte aussi l'admin.

## Sécurité

- Seuls les ports 22, 80 et 443 sont ouverts (`ufw`). L'app n'est jamais
  exposée directement.
- Connexion SSH par clé uniquement ; les mots de passe sont désactivés.
- La clé de déploiement de GitHub est **restreinte** dans
  `authorized_keys` : elle ne peut lancer que `deploy/deploy.sh` (pas de
  shell, pas de tunnel).
- Les mises à jour de sécurité d'Ubuntu s'installent automatiquement
  (`unattended-upgrades`).
- Le serveur ne contient que `GROQ_API_KEY`. **Jamais**
  `SCRAPINGBEE_API_KEY` : chaque visiteur fournit sa propre clé.

## Installation initiale (une seule fois)

1. Créer le serveur (OVHcloud VPS, Ubuntu 24.04) et y ajouter ta clé SSH
   publique (utilisateur `ubuntu` chez OVH).
2. Faire pointer le domaine vers son IP (enregistrement DNS `A`). En
   attendant d'avoir un domaine, on peut utiliser `<ip>.sslip.io`.
3. Depuis ton PC, lancer la préparation du serveur (avec `sudo`) :
   `ssh ubuntu@<ip> "sudo DEPLOY_PUBKEY='<clé publique de déploiement>' bash -s" < deploy/setup-server.sh`
4. Créer `/opt/pickmysupplier/deploy/.env` à partir de `.env.example`
   (propriétaire `deploy`, `chmod 600`).
5. Lancer le premier déploiement : `sudo -u deploy /opt/pickmysupplier/deploy/deploy.sh`.
6. Dans GitHub (Settings → Secrets and variables → Actions), ajouter :
   - `DEPLOY_HOST` : l'IP ou le domaine du serveur ;
   - `DEPLOY_SSH_KEY` : la clé **privée** de déploiement ;
   - `DEPLOY_KNOWN_HOSTS` : la sortie de `ssh-keyscan <ip>`.

Tant que ces secrets n'existent pas, l'action *Deploy* se termine sans rien
faire, et la CI n'est pas bloquée.

## Commandes utiles (sur le serveur)

```bash
cd /opt/pickmysupplier
docker compose -f deploy/docker-compose.yml ps        # état
docker compose -f deploy/docker-compose.yml logs -f   # logs en direct
docker compose -f deploy/docker-compose.yml restart   # redémarrage
```
