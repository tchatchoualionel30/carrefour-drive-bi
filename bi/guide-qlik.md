# Monter une feuille Qlik Sense

L’application locale produit deux fichiers de la même version du pipeline. Les exemples ci-dessous sont déjà disponibles dans [exemple](exemple). Pour les recréer, lancer `python extract.py --avec-incident` et récupérer les CSV dans `runtime/exports/`.

1. Créer une application Qlik Sense et déposer `drive_kpis.csv` et `drive_incidents.csv` dans les fichiers de données.
2. Ouvrir l’éditeur de chargement, coller [le script QVS](drive_qlik.qvs) et adapter `lib://DataFiles/` au nom de la connexion utilisée par l’espace si nécessaire. Recharger.
3. Créer des filtres `Jour`, `Drive` et `Rayon`, puis ajouter les objets ci-dessous. Le nom de la connexion et les droits de l’espace dépendent de l’installation Qlik.

| Objet | Dimensions ou mesure |
|---|---|
| Carte Unités commandées | `Sum([Unités commandées])` |
| Carte Taux de service | `Num(If(Sum([Unités commandées]) > 0, (Sum([Unités à l’identique]) + Sum([Unités substituées])) / Sum([Unités commandées])), '0.0%')` |
| Courbe de service | `Jour` en dimension et mesure Taux de service |
| Tableau par Drive | `Drive`, `Rayon`, `Sum([Unités non servies])`, `Sum([Lignes avec flux périmé])` |
| Détail des écarts | `Ligne de commande`, `Produit`, `Type d’écart`, `Stock observé`, `Âge du stock en minutes` |

Les deux tables partagent uniquement la clé `%JourDriveRayon`. Le taux est rapporté aux unités commandées du périmètre filtré.

La restitution exécutée et vérifiée pour le dépôt est l’application locale. Le script QVS et les données servent à la reprise dans un tenant Qlik disposant des droits nécessaires. [Documentation Qlik sur les fichiers de données](https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/DataSource/load-data-from-files.htm)
