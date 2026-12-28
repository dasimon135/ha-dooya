<!--
The opening post of https://forum.hacf.fr/t/79541, as it stood on 2026-12-28.
Update the thread by editing that post, and copy any change here. Nothing here is
posted automatically.
-->

> ### 📍 Nouveautés et support : sur GitHub
>
> Je maintiens cette intégration seul et bénévolement, alors tout est suivi au même endroit : **[signaler un bug ou poser une question](https://github.com/dasimon135/ha-dooya/issues/new/choose)**.
>
> Les nouveautés sont annoncées à la suite de ce fil, et **le Marketplace vous propose chaque mise à jour**, notes de version comprises. Sinon, flux RSS `https://github.com/dasimon135/ha-dooya/releases.atom`, ou **Watch → Releases** sur le dépôt.
>
> Ce fil reste ouvert pour l'entraide. Le [README](https://github.com/dasimon135/ha-dooya#readme) fait foi et reste à jour — ce message, non.


Bonjour à tous 👋

Je partage un petit projet perso autour de Home Assistant et des volets Dooya RF433.

J'ai mis en ligne une intégration custom qui permet de piloter des volets, stores ou rideaux motorisés Dooya directement depuis Home Assistant, sans passer par le hub Wi-Fi propriétaire. 🙂

Le projet s'appelle `ha-dooya`.

Concrètement, l'intégration permet de :

- créer de vraies entités `cover` dans Home Assistant

- envoyer Monter / Stop / Descendre en RF433

- estimer la position du volet sans capteur physique

- piloter une position intermédiaire directement depuis Home Assistant

- envoyer chaque commande 2 ou 3 fois si un moteur en rate à cause d'interférences

- configurer un volet manuellement si on connaît déjà son identifiant

- apprendre automatiquement l'identifiant et le canal à partir de la télécommande physique

La version actuelle repose sur un nœud ESPHome qui expose une action/service `transmit_dooya`, avec un montage RF433 du type ESP32 + CC1101. 🔧

Le mode apprentissage fonctionne maintenant en pratique : le nœud ESPHome publie l'événement `esphome.dooya_received`, Home Assistant récupère les informations de la télécommande, et l'intégration crée ensuite l'entité `cover` correspondante. 🎯

J'ai aussi ajouté une gestion de position estimée basée sur le temps d'ouverture et de fermeture, avec possibilité de recalage manuel si besoin. Ça ne remplace pas un vrai capteur de position, mais dans la pratique ça permet déjà un usage bien plus confortable au quotidien. 🙂

L'idée derrière tout ça est surtout d'éviter les bricolages avec une pile de boutons ESPHome pour chaque volet, et d'obtenir au final une intégration plus propre côté Home Assistant.

Le chemin valide à ce jour est :

- Home Assistant

- ESPHome

- ESP32

- CC1101

Le dépôt GitHub est ici :

`https://github.com/dasimon135/ha-dooya`

Pour l'installer : Paramètres → Marketplace, cherchez **Dooya RF Covers** et installez-la. Redémarrez si Home Assistant le demande, puis ajoutez l'intégration. 📦

Si certains veulent tester, je suis preneur de retours, notamment sur :

- d'autres moteurs compatibles Dooya ou OEM

- d'autres télécommandes compatibles

- la procédure ESPHome

- le comportement de la position estimée selon les moteurs

Si besoin, je peux aussi partager un exemple ESPHome minimal et aider à valider un montage. 🙌

Si vous avez du matériel compatible sous la main et envie d'essayer, vos retours m'intéressent vraiment. Merci d'avance 👌
