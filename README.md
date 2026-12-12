# Bot cotes boostées (lecture seule)

Ce bot ouvre les pages publiques des cotes boostées de Winamax, Betclic, PMU et Unibet. Il le fait sans compte et sans identifiant. Il ne clique sur rien et ne parie jamais. Il tourne tout seul sur GitHub à 11h20 et 18h20 (heure de Paris, en hiver). Il range ce qu'il a lu sur la branche `donnees` du dépôt. Claude lit ensuite cette branche pendant ses récaps de 11h55 et 18h55.

## Installation (une seule fois)

1. Sur github.com, clique sur New repository. Nomme-le `cotes-boostees-bot`, choisis Public, puis Create repository. Le dépôt doit être public pour que Claude puisse lire les résultats sans mot de passe. Il ne contient que des cotes publiques.
2. Sur la page du dépôt vide, clique sur « uploading an existing file ». Glisse `pom.xml`, `sources.json`, `README.md` et le dossier `src` (tiré du zip décompressé), puis Commit changes.
3. Clique sur Add file puis Create new file. Dans le nom, tape exactement `.github/workflows/cotes-boostees.yml`. Les barres obliques créent les dossiers. Colle le contenu du fichier du même nom présent dans le zip, puis Commit changes.
4. Va dans l'onglet Actions. Si GitHub le demande, autorise les workflows. Clique sur Cotes boostees, puis Run workflow. Le passage dure 3 à 5 minutes.
5. Donne à Claude le lien du dépôt.

## Ce que le bot produit (branche `donnees`)

Le fichier `data/status.json` résume le passage : heure, statut de chaque page, blocage éventuel. Les fichiers `data/<source>.txt` contiennent le texte de chaque page. Les fichiers `data/<source>.png` sont des captures d'écran qui servent à voir un blocage. Les fichiers `data/<source>-state.json` et `-xhr-N.json` sont les données brutes des sites qui parlent de boost.

## Modifier les pages lues

La liste des pages est dans `sources.json`. Claude pourra la corriger après le premier passage si une adresse n'est pas la bonne.

## Si l'enregistrement échoue

Si le dernier step affiche une erreur de permission, va dans Settings, puis Actions, puis General. Dans Workflow permissions, coche Read and write permissions et enregistre.
