## En langage simple

Ton `docker-compose.yml` est conçu pour que **tout marche tout de suite**, pas pour être sûr. Il ouvre des portes que tu ne veux pas ouvrir, et il y laisse un mot de passe connu de tout le monde. Notre travail est le même que pour DefectDojo : ne rien modifier dans `upstream/`, et écrire une **surcharge** qui ferme ce qui doit l'être. J'ai lu les deux fichiers, voici ce que j'y trouve.

## 1. Les ports publiés

| Service | Ce que publie le compose | Notre décision |
|---|---|---|
| `opensearch` | `9200:9200` (en dur, sur toutes les interfaces) | **Supprimer** : seul le backend en a besoin, par le réseau interne |
| `backend` | `${BACKEND_PORT}:5001` (« Here for debugging ») | **Supprimer** : le frontend relaie déjà `/api` |
| `shuffle-security` | 3002 et 3444 | **Ne pas démarrer** : interface optionnelle, inutile pour nous |
| `frontend` | 3001 (HTTP) et 3443 (HTTPS) | **Garder seulement le HTTPS (3443)**, sur l'adresse de ton choix |

Le premier point est le plus grave : le 9200 est **le même port que l'indexer de Wazuh**, et OpenSearch y répond avec `admin` / `StrongShufflePassword321!`, écrit dans le `.env` d'upstream. Un conflit de port et un mot de passe public, en une seule ligne.

## 2. Le piège du `.env` (le plus subtil)

Le compose contient `env_file: .env` pour le backend et Orborus. Ce chemin est lu **dans le dossier d'upstream**, donc dans le clone. Même si notre fichier `.env` est ailleurs, ces deux conteneurs liraient le `.env` d'upstream, avec son mot de passe par défaut. Deux mécanismes différents sont en jeu :

- `--env-file ../.env` sert à remplacer les `${VARIABLES}` écrites dans le compose ;
- `env_file:` (dans un service) injecte des variables **dans le conteneur**.

On les règle tous les deux : `--env-file` dans notre fonction `dc`, et dans l'override un `env_file: !override` pour les deux services. Notre `.env` serait une copie de celui d'upstream avec les valeurs changées, comme pour MISP.

## 3. Les données restent dans le clone

`DB_LOCATION`, `SHUFFLE_APP_HOTLOAD_LOCATION` et `SHUFFLE_FILE_LOCATION` valent `./shuffle-...`, donc la base, les apps et les fichiers atterriraient **dans `upstream/`**. On les place dans un dossier `data/` à côté, avec des **chemins absolus**. Raisons :
- pour la base, le volume est un montage par `driver_opts` : Docker n'y résout pas les chemins relatifs comme un montage ordinaire (à ma connaissance, à vérifier au premier essai) ;
- recloner `upstream/` pour changer de version ne détruit pas tes données.

Le dossier de la base doit **exister avant** le démarrage et appartenir à l'uid 1000, comme le demande la doc. Sur ton laptop, ton propre uid est déjà 1000 (on l'a vu dans ton `ls -ln`), donc aucun `sudo` ne devrait être nécessaire. Même leçon que ta clé : « qui est le conteneur, à qui est le fichier ».

## 4. Les secrets à générer avant le premier démarrage

- `SHUFFLE_ENCRYPTION_MODIFIER` est **vide**. Il chiffre tous les identifiants des apps, et s'il change, ils sont perdus : à générer, puis à sauvegarder.
- `SHUFFLE_OPENSEARCH_PASSWORD` **et** `OPENSEARCH_INITIAL_ADMIN_PASSWORD` doivent être identiques, et ne comptent qu'à la **première** initialisation de la base, comme ton mot de passe PostgreSQL. Si le premier démarrage échoue à cause de ça, il faudra vider le dossier de la base.
- Piège de génération : OpenSearch refuse les mots de passe trop faibles (majuscule, minuscule, chiffre et symbole). Un `openssl rand -hex` donne seulement des minuscules et des chiffres, donc je compléterai la valeur générée. C'est de mémoire, à confirmer dans les logs d'OpenSearch.

## 5. Le premier visiteur devient admin

`SHUFFLE_DEFAULT_USERNAME` et `SHUFFLE_DEFAULT_PASSWORD` sont vides : la doc dit que le compte admin se crée au premier accès à l'interface. Si tu exposes Shuffle sur le réseau avant de le faire, **n'importe qui peut devenir administrateur**. D'où la règle : on reste sur `127.0.0.1` jusqu'à ce que ton compte existe, puis on change l'adresse.

## 6. Le HTTPS : le même problème qu'avant, en pire

La doc dit que le port 3443 sert un certificat auto-signé pour `localhost` **fourni avec le frontend** (`./frontend/certs`). Si ce certificat est dans l'image publique, sa clé privée l'est aussi : n'importe qui peut la récupérer, donc chiffrer avec ne protège pas grand-chose. Comme pour DefectDojo, on veut monter **ton** certificat. Mais je ne sais pas où nginx l'attend dans le conteneur, ni quel utilisateur l'exécute. Je ne veux pas le deviner (un mauvais chemin = un nginx qui ne démarre pas), d'où la commande plus bas.

## 7. Ce que je documenterai sans le corriger

- **Le socket Docker est monté dans le backend et dans Orborus**, et Orborus tourne avec `seccomp:unconfined`, un filtre de sécurité désactivé. C'est le risque annoncé : sur la machine qui héberge ton SIEM, cela équivaut à un accès root. Le `docker-socket-proxy` de la doc est commenté dans le compose, mais il est lui-même `privileged`, donc il ne règle pas le problème sans réduire ses permissions.
- **`SHUFFLE_SKIPSSL_VERIFY=true`** : Shuffle ne vérifie pas les certificats des services qu'il appelle. Ça fera marcher DefectDojo et MISP malgré leurs certificats auto-signés, mais sans protection contre un usurpateur.
- **Mémoire** : OpenSearch réserve 3 Go de tas Java, et `SHUFFLE_APP_REPLICAS=3` lance 3 copies de chaque app. Pour le POC je baisserais le second à 1. Je le note dans le README.

## 8. Un point à vérifier au premier essai

Le compose règle `SHUFFLE_SWARM_CONFIG=run` sur Orborus : le mode Swarm de la doc, qui suppose normalement `docker swarm init`. Je ne sais pas comment Orborus réagit sur un Docker qui n'est pas en mode Swarm. On le verra dans `docker logs shuffle-orborus`.

## À quoi ressemblera la surcharge

```yaml
services:
  shuffle-security:
    profiles: ["disabled"]        # never started by default
  opensearch:
    ports: !reset []              # no published port at all
  backend:
    ports: !reset []
    env_file: !override [../.env] # read OUR .env, not upstream's
  orborus:
    env_file: !override [../.env]
  frontend:
    ports: !override
      - target: 443
        published: ${SHUFFLE_TLS_PORT:-3443}
        host_ip: ${SHUFFLE_BIND_IP:-127.0.0.1}
        protocol: tcp
    # + our certificate mounted (paths to confirm)
```

`!reset` et `!override` demandent Compose 2.24 ou plus, comme pour le reste. Ce sont des directives de fusion qui vont changer la structure d'un fichier que je ne peux pas tester ici : tu vérifieras le résultat avec `dc config`, comme pour DefectDojo.

## Ce dont j'ai besoin

Une seule commande, qui répond au point 6 (chemin du certificat et utilisateur du conteneur) :

```bash
docker pull ghcr.io/shuffle/shuffle-frontend:latest
docker run --rm --entrypoint sh ghcr.io/shuffle/shuffle-frontend:latest -c \
  'id; grep -rIn "ssl_certificate\|privkey\|fullchain" /etc /docker-entrypoint.d /*.sh 2>/dev/null | head -20'
```

Colle-moi la sortie (elle ne contient pas de secret). Ensuite, je te génère le README, la surcharge et le `.env.example` pour Shuffle, comme pour DefectDojo. On testera chez toi en local, sur `127.0.0.1`, avant de choisir l'interface du serveur.
