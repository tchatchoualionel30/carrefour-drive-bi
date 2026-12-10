# Utiliser le tableau de bord Qlik Sense

## Ouvrir la démonstration

Importer le fichier QVF dans un espace Qlik Cloud où tu peux ajouter une application. Il contient les données fictives et une feuille avec les KPI de taux de service et d’unités commandées, les unités non servies par Drive, l’évolution quotidienne du service et les écarts par type. [Application Qlik avec données](Carrefour-Drive-Qlik.qvf) · [Capture du tableau](../captures/04-tableau-qlik.png)

La recette Qlik a chargé 424 lignes de performance et 44 écarts, sans erreur ni clé synthétique. La feuille affiche **95,97 % de taux de service** et **16 908 unités commandées**. Sélectionner la barre **D01** affiche **96,06 %** et **4 264 unités**. Effacer la sélection rétablit les valeurs globales.

## Recharger ou reconstruire

Pour recharger les données fictives sans connexion externe, copier le script autonome dans l’éditeur de chargement, puis lancer **Charger les données**. [Script Qlik autonome](drive_qlik_inline.qvs)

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

La version CSV permet de recharger les mêmes visualisations avec un export plus récent du pipeline local. [Documentation Qlik sur les fichiers de données](https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/DataSource/load-data-from-files.htm)
