# Mise en ligne sur un VPS OVH

Ce guide met le site en ligne sur `https://marche-data.fr` : un VPS OVH sans GPU héberge le
site, la base et les tâches planifiées ; le modèle reste sur le PC (RTX 4090), relié au VPS par
un tunnel chiffré WireGuard. Coût : le VPS et le domaine, rien d'autre.

```
 Visiteurs ──HTTPS──> Caddy ──> site (FastAPI + assistant) ──> QuestDB      VPS OVH
                                        │ (tunnel WireGuard, 10.8.0.0/24)
                                        └──────────────> Ollama (qwen3:8b)  PC de Fanny
```

- Seul Caddy est exposé (ports 80 et 443). QuestDB n'est joignable que sur le réseau Docker
  interne, avec des mots de passe propres à la production.
- PC éteint : le site, les graphiques et le dernier point du jour restent servis ; l'assistant
  affiche « momentanément indisponible » ; le point du jour est rédigé dès que le PC revient
  (nouvel essai chaque heure de 8 h à 22 h).
- Testé en local le 8/12/2026 avec `docker-compose.prod.yml` : HTTPS, en-têtes de sécurité,
  limites du chat, modèle injoignable, ingestion et sauvegarde dans les conteneurs.

## 1. Commander (chez OVH, à faire par Fanny)

| Quoi | Choix conseillé | Pourquoi |
| --- | --- | --- |
| VPS | 2 vCores, **4 Go de RAM minimum**, 40 Go de disque ou plus, **Debian 12** | QuestDB (Java) + le site tiennent dans 4 Go ; pas besoin de GPU |
| Domaine | `marche-data.fr` (sans accent), zone DNS chez OVH | voir le choix du nom dans `docs/PLAN.md` |

Les prix changent : les vérifier sur la page de commande (ordre de grandeur dans `docs/PLAN.md`).
Ne prendre aucune option payante (sauvegarde automatique OVH, IP supplémentaire…) : les
sauvegardes sont faites par le projet (§ 8).

Après la commande, OVH envoie l'adresse IPv4 du VPS et l'accès `debian` (ou `root`).

## 2. Préparer le VPS (une fois)

Depuis le PC, envoyer une clé SSH puis se connecter :

```sh
ssh-copy-id debian@IP_DU_VPS
ssh debian@IP_DU_VPS
```

Sur le VPS :

```sh
# Utilisateur dédié au site, avec sudo
sudo adduser deploy && sudo usermod -aG sudo deploy
sudo mkdir -p /home/deploy/.ssh && sudo cp ~/.ssh/authorized_keys /home/deploy/.ssh/
sudo chown -R deploy:deploy /home/deploy/.ssh

# Connexion par clé uniquement (pas de mot de passe, pas de root)
sudo sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/; s/^#\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
sudo systemctl restart ssh

# Heure de Paris : les tâches planifiées de la crontab s'y réfèrent
sudo timedatectl set-timezone Europe/Paris

# Mises à jour de sécurité automatiques
sudo apt update && sudo apt install -y unattended-upgrades ufw git curl
sudo dpkg-reconfigure -plow unattended-upgrades

# Pare-feu : SSH, web, WireGuard
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw allow 443/udp
sudo ufw allow 51820/udp
sudo ufw enable

# Docker (dépôt officiel)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker deploy
```

Se reconnecter en `deploy` (`ssh deploy@IP_DU_VPS`) avant la suite.

> Docker ouvre lui-même les ports publiés, sans passer par `ufw`. Ici, seul Caddy publie des
> ports publics (80 et 443), ce qui est voulu. QuestDB publie sa console sur `127.0.0.1`
> seulement (§ 10), le site aucun.

## 3. DNS (zone OVH du domaine)

| Type | Nom | Valeur |
| --- | --- | --- |
| A | `marche-data.fr` (vide) | IPv4 du VPS |
| A | `www` | IPv4 du VPS |

**Ne pas créer d'enregistrement AAAA (IPv6)** pour l'instant : sans IPv6 activé dans Docker,
les visiteurs IPv6 arriveraient tous avec la même adresse interne, et la limite de questions
par visiteur deviendrait commune à tous. La propagation prend de quelques minutes à quelques
heures : `dig +short marche-data.fr` doit renvoyer l'IP du VPS avant l'étape 6.

## 4. Installer le code

Le dépôt n'est pas encore sur GitHub. Deux possibilités :

- **après accord de Fanny pour le publier** : `git clone https://github.com/faboussard/energy-briefing.git ~/marche-data`
  (dépôt privé : ajouter une « deploy key » en lecture seule sur GitHub) ;
- **sans GitHub**, depuis le PC :
  `rsync -a --exclude .venv --exclude .env --exclude logs ./ deploy@IP_DU_VPS:marche-data/`

Puis sur le VPS :

```sh
cd ~/marche-data
mkdir -p logs backups
```

## 5. Secrets (`.env`)

```sh
cp .env.prod.example .env
chmod 600 .env
openssl rand -hex 24   # à lancer deux fois : QDB_ADMIN_PASSWORD puis QDB_READONLY_PASSWORD
nano .env
```

À remplir : `DOMAIN`, `ACME_EMAIL` (avis de Let's Encrypt), les deux mots de passe QuestDB,
`AGSI_API_KEY`, `NTFY_TOPIC` (§ 9). `LLM_BASE_URL` reste `http://10.8.0.2:11434/v1` (§ 7).
Ce fichier ne quitte jamais le VPS.

## 6. Premier démarrage

```sh
C="docker compose -f docker-compose.prod.yml"
$C up -d --build questdb            # la base d'abord
scripts/job.sh backfill             # tout l'historique depuis 2015 (environ 5 min)
scripts/job.sh ingest --days 10     # actualités et stockages récents
$C up -d                            # site, flux bitcoin et Caddy (certificat HTTPS en 1 min)
$C ps                               # questdb et web : « healthy » ; stream : « running »
curl -I https://marche-data.fr      # 200, avec strict-transport-security
```

Pour reprendre les points du jour déjà rédigés sur le PC : voir § 8, restauration.

## 7. Relier le modèle : WireGuard entre le PC et le VPS

Le PC ouvre la connexion vers le VPS : aucun port à ouvrir sur la box. Ollama n'écoute que sur
l'adresse du tunnel, invisible depuis Internet et depuis le réseau local.
WireGuard demande les droits administrateur (`sudo`) sur les deux machines.

**Sur les deux machines** : `sudo apt install -y wireguard`, puis générer une paire de clés :

```sh
wg genkey | tee private.key | wg pubkey > public.key
```

**VPS** : `/etc/wireguard/wg0.conf`

```ini
[Interface]
Address = 10.8.0.1/24
ListenPort = 51820
PrivateKey = <clé privée du VPS>

[Peer]
# PC de Fanny
PublicKey = <clé publique du PC>
AllowedIPs = 10.8.0.2/32
```

**PC** : `/etc/wireguard/wg0.conf`

```ini
[Interface]
Address = 10.8.0.2/24
PrivateKey = <clé privée du PC>

[Peer]
# VPS
PublicKey = <clé publique du VPS>
Endpoint = marche-data.fr:51820
AllowedIPs = 10.8.0.1/32
# Garde le tunnel ouvert à travers la box
PersistentKeepalive = 25
```

**Pare-feu du tunnel sur le PC (indispensable).** Par défaut, le VPS peut joindre par le tunnel
tout ce qui écoute sur le PC (`0.0.0.0`), conteneurs Docker compris : si le VPS était piraté,
l'attaquant rebondirait vers le PC. On n'autorise donc, sur `wg0`, que le port d'Ollama venant
du VPS. Ajouter dans la section `[Interface]` du `wg0.conf` **du PC** (`%i` = `wg0`) :

```ini
# Entrées par le tunnel : réponses aux connexions du PC, Ollama depuis le VPS, rien d'autre.
PostUp = iptables -I INPUT -i %i -j DROP
PostUp = iptables -I INPUT -i %i -s 10.8.0.1 -p tcp --dport 11434 -j ACCEPT
PostUp = iptables -I INPUT -i %i -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
# Docker publie ses ports hors de la chaîne INPUT : même interdiction dans DOCKER-USER.
PostUp = iptables -N DOCKER-USER 2>/dev/null || true
PostUp = iptables -I DOCKER-USER -i %i -j DROP
PostUp = iptables -I DOCKER-USER -i %i -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
PreDown = iptables -D INPUT -i %i -j DROP
PreDown = iptables -D INPUT -i %i -s 10.8.0.1 -p tcp --dport 11434 -j ACCEPT
PreDown = iptables -D INPUT -i %i -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
PreDown = iptables -D DOCKER-USER -i %i -j DROP
PreDown = iptables -D DOCKER-USER -i %i -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
```

Ces règles ne concernent que le tunnel : le reste du réseau du PC ne change pas.

Sur les deux machines : `sudo systemctl enable --now wg-quick@wg0`, puis vérifier avec
`ping 10.8.0.1` depuis le PC et `sudo wg` (ligne « latest handshake »).

Supprimer ensuite les fichiers `private.key` : la clé est dans la configuration.

**Ollama sur le PC**, à l'écoute du tunnel seulement. Service utilisateur
`~/.config/systemd/user/ollama.service` :

```ini
[Unit]
Description=Ollama (modèle du site, via WireGuard)

[Service]
Environment=OLLAMA_HOST=10.8.0.2:11434
# Attendre que le tunnel ait son adresse, sinon Ollama ne peut pas s'y attacher
ExecStartPre=/bin/sh -c 'until ip -4 addr show wg0 | grep -q 10.8.0.2; do sleep 2; done'
ExecStart=%h/.local/ollama/bin/ollama serve
Restart=always

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload && systemctl --user enable --now ollama
sudo loginctl enable-linger $USER   # démarre au boot, sans session ouverte
```

En local, le `.env` du PC passe alors à `LLM_BASE_URL=http://10.8.0.2:11434/v1`.
Test depuis le VPS : `curl http://10.8.0.2:11434/api/tags` liste `qwen3:8b`. Contrôle du
pare-feu, toujours depuis le VPS : un autre port du PC doit rester muet, par exemple
`curl -m 5 http://10.8.0.2:8042` → délai dépassé (et non une réponse).

> Sans droits `sudo` sur le PC : remplacer WireGuard par un tunnel SSH inverse (`ssh -R`),
> lancé par l'utilisateur. À mettre en place sur demande.

## 8. Sauvegardes et restauration

Les prix et les stockages se rechargent depuis les sources (`backfill`, 5 min) : seules les
données impossibles à recharger sont sauvegardées, chaque nuit à 3 h (14 jours gardés), dans
`~/marche-data/backups/AAAA-MM-JJ/` : points du jour, actualités, journal des ingestions.
Quelques Mo, 0 €.

**Copie hors du VPS** (indispensable : un VPS perdu emporte ses sauvegardes). Depuis le PC,
crontab de Fanny :

```
30 9 * * *  rsync -a deploy@marche-data.fr:marche-data/backups/ ~/marche-data-backups/
```

**Restauration** sur un VPS neuf : étapes 2 à 6, puis :

```sh
rsync -a ~/marche-data-backups/ deploy@IP_DU_VPS:marche-data/backups/   # depuis le PC
scripts/job.sh restore backups/AAAA-MM-JJ                                # sur le VPS
```

Procédure testée automatiquement (`tests/test_public.py`, base vidée puis restaurée) et
sauvegarde vérifiée dans le conteneur de production.

## 9. Tâches planifiées et alertes

```sh
crontab -e     # coller le contenu de scripts/crontab.prod.example
```

| Heure | Tâche |
| --- | --- |
| 7 h | données de la veille + point du jour |
| 8 h 15 à 22 h 15 | point du jour s'il manque (PC éteint à 7 h) |
| 13 h 30 | prix day-ahead du lendemain |
| 3 h | sauvegarde, puis contrôle du disque |

**Alertes** : installer l'application gratuite **ntfy** sur le téléphone et s'abonner au sujet
`NTFY_TOPIC` du `.env` (nom long et aléatoire : `openssl rand -hex 12`). Une notification
arrive si l'ingestion ou le point du jour de 7 h échoue, ou si le disque dépasse 80 %.

## 10. Exploitation courante

| Besoin | Commande (dans `~/marche-data`) |
| --- | --- |
| État des services | `docker compose -f docker-compose.prod.yml ps` |
| Journaux du site | `docker compose -f docker-compose.prod.yml logs -f web` |
| Journaux des tâches | `tail -f logs/daily.log` |
| Flux bitcoin en direct | `$C logs -f stream` : une ligne par minute (messages reçus par plateforme, lignes écrites, perdues) |
| Mise à jour du code | automatique : `git push` sur `main` → CI/CD (§ 12). Secours sans la CI : `git pull`, puis `docker compose -f docker-compose.prod.yml up -d --build` |
| Revenir à une version | `scripts/deploy.sh deploy <commit>` (image déjà sur le VPS ou publique) |
| Couper l'assistant | `CHAT_ENABLED=false` dans `.env`, puis `up -d` |
| Flux RSS refusé (403 dans le journal `news`) | ajouter son nom (celui de `sources/news.py`) à `NEWS_SKIP_FEEDS` dans `.env`, séparé par des virgules, puis `up -d` |
| Console QuestDB | depuis le PC : `ssh -L 9001:127.0.0.1:9000 deploy@marche-data.fr`, puis http://127.0.0.1:9001 (identifiant `admin`, mot de passe `QDB_ADMIN_PASSWORD`) |

Les journaux Docker sont au format JSON avec rotation (3 × 10 Mo par service).

## 11. Bitcoin en temps réel, or et ETF

**Le flux** (`stream`, toujours en marche) reçoit chaque transaction de Kraken, Coinbase et
Bitstamp, et chaque changement du meilleur prix de Kraken : de l'ordre de 50 à 150 messages
par seconde, plusieurs millions de lignes par jour. Connexions sortantes seulement : aucun
port à ouvrir. Une plateforme qui coupe est reconnectée seule ; si QuestDB redémarre, les
lignes attendent en mémoire.

**Place sur le disque** : QuestDB supprime seul les transactions de plus de 30 jours et le
carnet de plus de 7 jours (TTL). Chaque jour, `energy ingest` convertit les journées closes
au format Parquet, compressé. Estimation : environ 1 Go au plus en régime établi, à vérifier
la première semaine avec `df -h /` (l'alerte `scripts/job.sh disk` prévient à 80 %). Les
bougies d'une minute (`crypto_trades_1m`, quelques milliers de lignes par jour) restent.

Pour réduire la rétention si le disque est petit (exemple : 3 jours de carnet), dans la
console QuestDB (§ 10) : `ALTER TABLE crypto_quotes SET TTL 3 DAYS`.

**Cours quotidien** : CoinGecko, sans clé (un an d'historique). La mention « Data provided by
CoinGecko » avec lien est obligatoire : elle figure sur la page Bitcoin et en pied de page.

**ETF et or : décision de publication.** Aucune source gratuite trouvée n'autorise la
republication des cours d'ETF ou de l'or. Yahoo Finance (utilisé ici) l'interdit dans ses
conditions, comme pour le TTF. Le site les affiche seulement avec `PUBLISH_ETF=true` dans `.env`
(défaut : `false`, les pages ETF et Or disparaissent ; décision de publier prise le 15/12/2026). Pour couper en cas de demande de retrait : `PUBLISH_ETF=false`, puis
`docker compose -f docker-compose.prod.yml up -d`.

## 12. Intégration et déploiement continus (GitHub Actions)

`.github/workflows/ci.yml`, à chaque push et pull request :

1. **Lint et tests** : ruff, puis pytest, tests d'intégration compris (QuestDB jetable dans le
   runner GitHub).
2. **Image** : construction en deux étapes (cache des couches dans GitHub Actions), scan Trivy
   (échec sur une faille critique corrigeable), puis, sur `main` seulement, publication sur
   `ghcr.io/faboussard/energy-briefing:<commit>` et `:latest`, avec SBOM et attestation de
   provenance.
3. **Déploiement** (sur `main`) : SSH vers le VPS avec une clé qui ne peut lancer que
   `scripts/deploy.sh` ; le script avance le code au commit, télécharge l'image, redémarre ce
   qui change, attend le healthcheck et revient à l'image précédente en cas d'échec. Puis
   vérification de `/` et `/api/config` depuis Internet.

Le VPS ne construit plus d'image : il ne fait que télécharger. Le dépôt du VPS reste en lecture
seule (clé de déploiement GitHub sans écriture) : on pousse depuis le PC.

Mise en place (une fois) :

| Où | Quoi |
| --- | --- |
| VPS | `ssh-keygen -t ed25519 -N "" -C ci-deploy -f ~/.ssh/ci_deploy`, puis ajouter à `~/.ssh/authorized_keys` : `command="/home/ubuntu/energy-briefing/scripts/deploy.sh",restrict <contenu de ci_deploy.pub>` |
| GitHub, Settings → Environments → `production` | secrets `VPS_SSH_KEY` (contenu de `~/.ssh/ci_deploy`, puis supprimer ce fichier du VPS), `VPS_HOST`, `VPS_USER` (`ubuntu`), `VPS_KNOWN_HOSTS` (`ssh-keyscan -t ed25519 <hôte>`) ; variable `SITE_URL` (`https://<domaine>`). Option : « Required reviewers » pour valider chaque mise en ligne |
| `.env` du VPS | `IMAGE_TAG` est écrit par `deploy.sh` : ne pas le modifier à la main |

## Ce que voit le public

- Assistant : 10 questions par heure et par visiteur, une à la fois, 200 par jour pour tout le
  site, 2 en parallèle, 120 s maximum par question. Pas de SQL libre : seulement les outils
  métier (`CHAT_SQL_TOOLS=false`). Réglages dans `.env`.
- Questions fréquentes : une première question déjà posée (même texte, mêmes données) est
  resservie depuis la mémoire pendant 1 h, sans appel au modèle ni quota consommé
  (`CHAT_CACHE_TTL_S`).
- Prix du gaz : moyenne mensuelle du TTF publiée par l'Insee (Licence Ouverte 2.0). Pas de
  prix du gaz Yahoo (`PUBLISH_TTF` forcé à `false`).
- Polices servies par le site : aucune requête vers Google (RGPD).
- `/healthz` : 404 depuis Internet (Caddy), disponible en interne. `/docs`, `/redoc`,
  `/openapi.json` : coupés dans le site lui-même (`API_DOCS=false`) et bloqués par Caddy.
- Routes de données (`/api/...` sauf le chat) : résultat gardé 60 s en mémoire
  (`API_CACHE_TTL_S`), pour qu'un robot qui appelle le site en boucle ne charge pas la base.
- Prix du gaz Yahoo : ni publié ni même téléchargé (`PUBLISH_TTF=false`).
- Surveillance externe (UptimeRobot...) : `HEAD /` répond 200 (et non 405).
- Clé AGSI : envoyée en en-tête, jamais suivie sur une redirection, masquée (`***`) dans les messages d'erreur du journal.
- Bitcoin : agrégats seulement (prix moyen pondéré, volumes, nombre de transactions), jamais
  les transactions brutes ; mention CoinGecko visible.
- ETF et or : seulement si `PUBLISH_ETF=true` (§ 11) ; sinon ni téléchargés ni affichés.
- Images Docker à version fixe (`questdb:10.2.0`, `caddy:2.11.9-alpine`) : une mise à jour
  est un choix, pas une surprise. Pour monter de version : changer le numéro, puis
  `docker compose -f docker-compose.prod.yml up -d`.
