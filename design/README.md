# OSC Design — atelier privé

Atelier : https://family.oscrown.fr

Connexion OSC : https://accounts.oscrown.fr

Atelier de conversation, création et retouche d’images utilisant un module isolé
 de TRINITY Agent. Le serveur ne charge pas le moteur d’administration : aucun
terminal, outil système, accès SSH ou outil de publication n’est exposé au chat.

## État de livraison et crédit

Le serveur privilégie Groq puis OpenRouter Free pour les échanges courants
sans recherche ni pièce jointe. Il évalue localement la demande et les tours
précédents pour les relances courtes. Le sélecteur de détail ne participe pas
à ce choix. Les analyses complexes et les recherches gardent la priorité OpenAI.

Quand les relais gratuits refusent une demande courante pour quota (402 ou 429),
OpenAI prend le relais une seule fois si son crédit vérifié le permet. Le plafond
local reste obligatoire. Une erreur réseau incertaine ne déclenche pas ce basculement.

Au plafond local ou après un refus OpenAI 402 ou 429, les requêtes texte passent
sur les trois modèles Groq de TRINITY Chat puis sur OpenRouter Free avec un prix
maximum nul. Une limite temporaire 429 libère la réservation et conserve le crédit actif.
Le fichier /run/groq/GROQ_API_KEY du volume externe osc-design-groq (lecture seule) est réservé au compte du
service et doit être renouvelé avec celui de TRINITY Chat. Le quota et la tarification
Groq dépendent du compte partagé. Les entrées avec image passent directement
sur OpenRouter en secours. La génération d’images reste réservée à OpenAI.

Les images utilisent `gpt-image-2.5-flare-2026-09-08` et le texte OpenAI
`gpt-4.1-mini`. La clé a été vérifiée par une lecture du catalogue, sans génération.
La facturation OpenAI ne peut pas être consultée avec cette clé : l’accès au
relevé de crédits exige une session navigateur. L’activation des images nécessite
une vérification dans l’organisation Personal : crédit offert restant, date
exacte d’expiration, identifiant d’organisation, absence de crédits achetés et
recharge automatique désactivée. Le crédit Pro ne doit pas être confondu avec
un solde arbitraire de 100 dollars ou un budget remis à zéro au premier du mois.

Le fichier privé `/etc/trinity/osc-design/credit-policy.json` est initialement
fermé (`enabled: false`). Il n’est jamais accessible ni modifiable depuis le
site. Une vérification réelle du cycle est nécessaire avant son activation.
Une expiration ou un crédit refusé bloque OpenAI et conserve le chat gratuit.
Aucun renouvellement local automatique ne simule un versement OpenAI.

Le plafond local réserve **2 dollars par image** et **0,05 dollar par réponse
texte OpenAI**, avant l’appel, dans une transaction SQLite. Ces réservations
conservatrices ne sont pas un relevé de coût réel. Elles restent comptées après
une erreur, un redémarrage ou une réponse incertaine. Il n’y a jamais de relance
automatique d’un appel OpenAI. Le compteur ne mesure pas les autres clients de
l’organisation, et ne suffit donc pas à garantir à lui seul l’absence de frais.
La protection fournisseur dépend de l’absence de crédit acheté et de recharge.
Un changement de facturation de l’organisation impose de reverrouiller OpenAI.

## Comprendre le code et les commandes

- `trinity_agent/design_server.py` reçoit les demandes du navigateur et vérifie
  la connexion. `Studio.policy/status/reserve` contrôle le crédit et réserve le
  budget. `Studio.chat` prépare le contexte, puis choisit OpenAI autorisé ou le
  relais gratuit. `Studio.openai` appelle uniquement l’API officielle OpenAI.
  `Studio.free_chat` choisit Groq puis OpenRouter Free.
- `trinity_agent/osc_identity.py` gère les comptes OSC distincts de TRINITY.
  `seed_owner` crée uniquement le premier compte, sans remplacer un compte existant.
  `login` vérifie l’adresse e-mail et le mot de passe, puis émet une autorisation
  temporaire de cinq minutes pour la seconde étape. Cela ne connecte pas encore
  l’utilisateur. `verify` vérifie le code à six chiffres envoyé par e-mail, valable cinq minutes et
  utilisable une seule fois. Cinq essais incorrects bloquent cette demande.
  À la première connexion, un nouveau mot de passe d’au moins 14 caractères et
  la validation du code reçu par e-mail sont obligatoires.
  Argon2id transforme le mot de passe en empreinte coûteuse à deviner (64 Mo par
  vérification, une seule à la fois). HMAC-SHA256 protège le code avec `identity.key` et
  l’identifiant unique de la demande : aucun code en clair dans la base.
  Les sessions sont enregistrées sous forme d’empreintes, expirent après 30 minutes
  sans activité ou 12 heures au maximum et sont révoquées à la déconnexion.
  La limitation des tentatives persiste après redémarrage.
- `Handler.dispatch` sépare les routes Accounts des routes Design et vérifie
  l’autorisation d’accès à l’atelier. Le navigateur reçoit un cookie HTTPS
  inaccessible aux scripts, partagé entre les sous-domaines OSC. Chaque écriture
  vérifie l’origine exacte de la page et un en-tête spécifique pour empêcher les
  demandes provenant d’un autre site. Les sous-domaines OSC doivent donc tous
  rester sous contrôle, puisqu’ils partagent le domaine du cookie.
- `Studio.store_image` vérifie, décode et réencode les PNG/JPEG/WebP. Les images
  sont limitées à 8 Mo, 16 mégapixels puis ramenées à 2048 pixels maximum par
  côté. Les métadonnées sont supprimées. Les SVG et animations importés sont
  refusés. Le stockage d’images s’arrête à 2 Go sans supprimer de création.
- `design/public/index.html` définit les écrans ; `style.css` leur apparence ;
  `app.js` gère connexion, historique, import, demande et téléchargement. Le
  texte reçu est inséré comme texte, sans exécuter de HTML renvoyé par un modèle.
- `design/public/login.html`, `login.css` et `login.js` définissent la page de
  connexion OSC, son apparence et ses étapes. `login-hero.png` contient le dessin
  MINI transparent ; la police est réglée sur `#a4a4a4` et l’accent sur `#ff7800`.
  Le chat possède un fond blanc et conserve sa barre latérale sombre.
- `design/Dockerfile` prépare l’environnement Alpine/Python avec traitement
  d’images et hachage de mots de passe.
  `design/compose.json` lance le conteneur `osc-design` sans droits root, avec
  système de fichiers applicatif en lecture seule, mémoire limitée à 512 Mo,
  un processeur maximum et aucun privilège d’administration.
- `/var/lib/trinity/osc-design/studio.sqlite3` contient le registre commun des
  réservations de coût. Ses anciennes tables de conversations et d’images sont
  vidées après migration vérifiée ; une sauvegarde de retour arrière est conservée.
  `identity.sqlite3` contient les comptes, les sessions et les limites de connexion.
  Les créations actives sont désormais sur CLOUD, comme détaillé ci-dessous.
  Ils restent après le remplacement du conteneur. Les clés et paramètres sont
  montés en lecture seule depuis `/etc/trinity/osc-design`.
- Nginx sur TRINITY-SERVER termine HTTPS puis transmet au port privé
  `192.168.4.3:8896`. Les règles réseau autorisent ce trajet précis. Le certificat
  utilise le renouvellement Let's Encrypt déjà en place.

Les textes et images de référence sont envoyés au fournisseur qui traite la
demande. Le relais gratuit peut sélectionner différents fournisseurs OpenRouter.
Les résultats sont enregistrés localement ; aucun fichier d’administration ou
secret n’est ajouté aux conversations. La clé OpenAI n’est jamais envoyée au
navigateur ou à OpenRouter.

Le compte propriétaire utilise `stopyz@gmail.com`. Son mot de passe
provisoire est remis dans `/home/coder/.config/osc-design-access.txt` (fichier
privé). Il doit être remplacé lors de la première connexion avant l’envoi
du code reçu par e-mail. Un écran distinct demande ensuite ce code. Aucune inscription publique n’est configurée. Le code est
envoyé sous le nom OSC par le relais OVH existant, depuis support@trinity-net.com.
La connexion au relais impose TLS avec vérification du certificat ; un échec
d’envoi invalide la demande. Les paramètres privés sont dans `smtp.json`.
Ne pas publier ni committer le fichier d’accès, les paramètres SMTP, la base
d’identité ou sa clé privée.

## Vérification et exploitation

Depuis le poste d’administration avec le socket Docker du serveur :

```sh
docker run --rm --network none --read-only --tmpfs /tmp:rw,size=64m,mode=1777 -v /var/docker/docker_ide:/review:ro -e PYTHONPATH=/review --entrypoint python3 osc-design:20261217 -m unittest discover -s /review/design -p 'test_*.py'
node --check /home/coder/TRINITY-DOCKER/var/docker/docker_ide/design/public/app.js
```

La première commande vérifie l’authentification, les limites, la concurrence,
les erreurs et le relais gratuit avec des réponses simulées, sans dépense API.
Les dépendances de traitement d’images et de cryptographie sont présentes dans
l’image Docker livrée. La seconde vérifie la syntaxe du JavaScript.

```sh
tar -C /home/coder/TRINITY-DOCKER/var/docker/docker_ide -cf - design/Dockerfile design/public trinity_agent/__init__.py trinity_agent/providers.py trinity_agent/design_server.py trinity_agent/osc_identity.py | docker build -t osc-design:20261217 -f design/Dockerfile -
docker compose -f /home/coder/TRINITY-DOCKER/var/docker/docker_ide/design/compose.json up -d
```

La construction transmet uniquement les fichiers explicitement listés : aucun
secret ou historique n’entre dans l’image. `up -d` démarre ou remplace uniquement
l’atelier, en gardant son stockage. Le tag identifie cette livraison.

```sh
docker inspect --format '{{.State.Health.Status}}' osc-design
curl --fail https://family.oscrown.fr/healthz
```

Le contrôle Docker prouve que le processus répond localement. Le contrôle HTTPS
vérifie aussi le DNS, le certificat, Nginx et le chemin réseau. Aucun des deux ne
prouve une génération réelle. Les captures navigateur et le relais gratuit sont
vérifiés séparément. Les générations OpenAI restent non vérifiées tant que la
facturation n’est pas validée.

Pour arrêter l’atelier sans toucher aux autres services ni aux données :

```sh
docker compose -f /home/coder/TRINITY-DOCKER/var/docker/docker_ide/design/compose.json stop
```

Sources :
- https://developers.openai.com/api/docs/guides/chatgpt-api-credits
- https://developers.openai.com/api/docs/guides/image-generation
- https://developers.openai.com/api/docs/models/gpt-image-2.5-flare
- https://openrouter.ai/openrouter/free

## Préparation du visuel

Le hero a été préparé avec l’outil intégré d’édition d’image, sans utilisation
 de la clé API du projet. Consigne : conserver le dessin de profil MINI, rendre
transparent le fond ainsi que les zones blanches intérieures, recolorer les traits
 en `#a4a4a4` et conserver uniquement le point de roue avant en `#ff7800`.
L’asset consommé par la page est `design/public/login-hero.png`. Son canal
transparent sert de masque dans CSS : la surface grise fixe exactement la teinte
des traits et une petite zone orange fixe celle du point, sans fond visible.

## Vérifications de cette livraison

Le 17 décembre 2026 : 32 tests isolés passants (identité, code e-mail, refus TLS,
limites de crédit, routes HTTP, autorisations, images et absence de relance).
Le navigateur a vérifié les vues ordinateur et mobile avec données simulées,
y compris les deux parcours de code e-mail, sans débordement horizontal ni erreur
JavaScript. Les pages, le hero et les favicons répondent en HTTPS avant connexion ;
les conversations privées refusent les visiteurs non connectés.
Avant le changement d’adresse, un envoi réel de code a été accepté par le relais
et sa réception sur l’ancienne adresse a été confirmée par le propriétaire. Ce test n’a créé aucune session. Le propriétaire choisira
lui-même son mot de passe définitif lors de la première connexion.
Les images OpenAI restent bloquées jusqu’à vérification du crédit offert.

## Comptes familiaux et stockage individuel

Les comptes autorisés sont `stopyz@gmail.com`, `ncharbonnel@gmail.com`,
`yubonnin@gmail.com` et `zobonnin@gmail.com`. L’ancienne adresse du propriétaire
est remplacée en conservant son identifiant interne et son historique. Le mot de
passe provisoire communiqué par le propriétaire doit être changé au premier
accès : aucun chat n’est accessible avant ce changement et le code reçu par mail.
Le nouveau mot de passe doit être distinct et comporter au moins 14 caractères.
Un navigateur inconnu exige un code e-mail. Après un code valide, la case
« Se souvenir de ce navigateur » crée un cookie sécurisé réservé à Accounts
pour 24 heures fixes. Le mot de passe reste requis. La durée ne se renouvelle
pas lors des connexions et le changement de mot de passe invalide ce souvenir. Une session ouverte
reste valide lorsque le navigateur change de mode d’affichage et conserve son
cookie. Sans ce cookie, une connexion est nécessaire. La session mémorisée
expire à la fin des 24 heures. Les limites de 30 minutes d’inactivité et de
12 heures s’appliquent aux sessions ordinaires.

La méthode administrative `Identity.provision_accounts` réalise le changement
d’adresse, la création des comptes, la pose du mot de passe provisoire et la
révocation des anciennes sessions dans une seule transaction. Une transaction
est une opération qui réussit entièrement ou ne modifie rien. Un reçu privé
empêche qu’une répétition identique réinitialise un mot de passe déjà choisi.
Cette méthode n’est accessible ni depuis le navigateur ni au démarrage.

Le serveur `Workspaces` choisit le dossier depuis l’identifiant du compte connecté,
jamais depuis une adresse ou un identifiant fourni par le navigateur. Les données
sont placées sur TRINITY-CLOUD dans :

```
/mnt/ENTREPRISE/SERVER/TRINITY/osc-design/users/<identifiant>/osc-design/
  conversations/<identifiant-conversation>.json
  images/<identifiant-image>
```

Chaque fichier JSON contient une conversation et ses messages. Les images sont
des PNG normalisés, même lorsque leur nom n’a pas d’extension. `CloudStudio`
écrit d’abord un fichier temporaire privé, synchronise son contenu puis le
renomme : une écriture interrompue ne remplace pas un historique valide par un
fichier partiel. Les lectures d’images et de conversations restent limitées au
dossier du compte connecté. Connaître l’identifiant d’un autre contenu ne donne
aucun accès à celui-ci.

Un montage SSHFS dédié relie ce seul dossier CLOUD à `/mnt/osc-design-users` sur
DOCKER puis à `/users` dans le conteneur. SSHFS transporte les fichiers par une
connexion SSH chiffrée. Le montage global d’administration CLOUD reste inchangé.
Le service OpenRC `osc-design-storage` monte ce stockage avant Docker, se reconnecte
en cas de coupure et vérifie un marqueur distant. Le point local sans montage est
inaccessible au compte applicatif. Si le stockage ne répond plus, les créations
s’arrêtent ; aucun repli sur le disque local n’est prévu. Après un démontage/remontage
manuel du stockage, recréer le conteneur pour renouveler son montage lié.

Les bases SQLite d’identité et de budget restent sur DOCKER : elles contiennent
les comptes et les réservations de coût, pas les conversations actives. Cela évite
les verrous de base de données à travers SSHFS. Tous les comptes partagent le même
budget OpenAI et les mêmes limites de traitements simultanés : quatre comptes ne
créent pas quatre crédits de 100 dollars. Les anciens fichiers restent dans une
sauvegarde locale de retour arrière ; ils ne sont plus utilisés pour le chat.

La connexion est centralisée sur Accounts. Design redirige les visiteurs sans
session vers cette page. Le logo d’en-tête est blanc ; la favicon est orange avec
son trait inférieur noir. Le hero MINI conserve ses traits gris et son point orange.

Validation après migration : les quatre comptes portent l’obligation de changement
de mot de passe, aucune ancienne session ou demande de code ne subsiste. Une
conversation de deux messages a été transférée au propriétaire ; les trois autres
historiques sont vides. Les fichiers ont été relus directement sur TRINITY-CLOUD.
Les tests HTTP refusent l’accès croisé même avec l’identifiant d’une conversation
connue et ignorent un identifiant utilisateur injecté dans la demande. Les essais
avec stockage indisponible ne déclenchent aucun appel fournisseur. Le rendu
ordinateur/mobile, la redirection vers Accounts et les étapes de connexion ont
été vérifiés dans un navigateur avec des comptes fictifs, sans envoyer de message
aux nouveaux utilisateurs. Les logos et favicons publics correspondent aux fichiers
corrigés. Les images OpenAI restent désactivées en attente du crédit vérifié.

Le parcours sépare désormais `/api/auth/password` (enregistrement du nouveau
mot de passe puis envoi serveur) et `/api/auth/verify` (code seul et choix de
mémorisation). Si le relais mail échoue, reconnectez-vous avec le nouveau mot
de passe déjà enregistré. Les 35 tests serveur passent, ainsi que le parcours
mobile simulé sans envoi réel : écrans distincts, bouton œil, placeholders à 0.66.

### Dossiers et complexité

La barre latérale permet de créer, ouvrir, renommer et supprimer des dossiers.
Le sélecteur « Dossier » classe la conversation ouverte ou choisit le dossier de
la prochaine création. Supprimer un dossier conserve ses conversations dans
« Sans dossier ». Le classement est enregistré dans `folders.json` sous
`/users/<identifiant>/osc-design/`, avec remplacement atomique du fichier ;
les conversations et images existantes ne sont pas déplacées ni effacées.
Les routes `/api/folders` utilisent uniquement le compte de la session OSC.

Le sélecteur « Complexité » propose Simple, Standard et Approfondie. Le serveur
valide ce choix et ajoute une consigne de détail au texte ou au brief de l’image.
Le niveau est conservé dans la réponse et restauré à la réouverture de la
conversation. Il ne change ni le modèle, ni le plafond de sortie de texte,
ni la qualité d’image sélectionnée, ni les réservations de crédit. Ce réglage
ne constitue pas un paramètre natif d’effort de raisonnement du fournisseur.
