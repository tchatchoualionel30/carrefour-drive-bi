# Pilotage du taux de service Carrefour Drive

Projet de candidature de Lionel Tchatchoua Njanjo pour l’alternance Data / BI & Innovation à Massy. L’application montre comment diagnostiquer des articles manquants ou remplacés en Drive, fiabiliser les données de préparation et contrôler une nouvelle version du pipeline. Les Drives, les produits, les volumes et les incidents sont fictifs. [Carrefour Drive · Produits remplacés](https://www.carrefour.fr/faq?question=quest-ce-quun-produit-remplace-comment-le-faire-rembourser)

![Tableau de bord Drive avec les taux de service et la répartition des écarts](captures/01-performance-drive.png)

[Guide PDF](docs/guide-pilotage-drive.pdf) · [Investigation](captures/02-investigation-drive.png) · [Recette bloquée](captures/03-recette-bloquante.png) · [Application Qlik avec données](bi/Carrefour-Drive-Qlik.qvf)

## Lancer la démonstration

Python 3.11 ou plus récent. Sous PowerShell, depuis le dossier cloné :

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

Sur macOS ou Linux, utiliser `.venv/bin/python`. L’application initialise l’historique fictif au premier lancement. `DRIVE_DEMO_DB` permet d’utiliser un autre fichier SQLite pour repartir d’un historique neuf.

1. Dans **Recette et publication**, charger **Promotion · rupture et flux périmé**. La version 2 contient 1 048 lignes de commande après dédoublonnage du lot.
2. Dans **Écarts et fraîcheur**, observer les lignes du 28 novembre. Bel-Orme a un stock nul observé dix minutes avant la commande. Val-des-Aunes a une observation de 25 unités vieille de quatre heures. Les preuves conservent les deux horodatages.
3. Charger **Lot invalide · recette bloquante**. Les contrôles relèvent un doublon conflictuel, un ordre d’événements incohérent et une quantité invalide. La version valide 2 reste consultable.
4. Charger **Correction tardive du stock**. La version 3 révise les écarts du jour sans augmenter le nombre de lignes. Rejouer le même lot pour constater que la publication reste stable.

## Modèle de données

Le prototype conserve séparément les événements bruts, la version de faits publiée et les décisions de recette. Il résout chaque ligne de commande à la version d’événement connue, puis joint le dernier stock observé avant la commande dans la fenêtre prise en compte. Le taux de service comprend les unités de remplacement servies. Le taux à l’identique suit les unités d’origine. Les taux s’agrègent par les volumes, à la granularité jour, Drive et rayon.

Le scénario classe le stock en quatre états d’écart. Une observation périmée ou absente est signalée à part. La correction tardive modifie l’état historique après relecture du lot source. Le journal conserve la version publique et la décision sur chaque lot.

## BI et intégration

La restitution a été vérifiée dans Streamlit et dans Qlik Cloud. Dans Qlik, le chargement a produit 424 lignes de performance et 44 écarts, sans erreur ni clé synthétique. Le tableau affiche **95,97 % de taux de service** pour **16 908 unités commandées**. La sélection du Drive D01 ramène ces mesures à **96,06 %** et **4 264 unités**. [Capture du tableau Qlik](captures/04-tableau-qlik.png)

Le kit Qlik fournit le QVF avec données, le script de chargement autonome, les CSV et les expressions de reprise. Le même export peut servir de source tabulaire dans Looker Studio. [Guide Qlik Sense](bi/guide-qlik.md) · [Script Qlik autonome](bi/drive_qlik_inline.qvs)

Le [parcours Dataform et BigQuery](dataform/README.md) fournit les sources, les assertions et le modèle incrémental. La compilation Dataform a été exécutée localement. Un projet GCP authentifié et un dataset de recette sont nécessaires pour exécuter les jobs BigQuery. La [configuration GitLab CI/CD](.gitlab-ci.yml) reprend les commandes de recette et de compilation.

## Rejouer les tests et le banc FinOps

```text
python -m unittest discover -s tests
python -m drive_bi.rehearse
python -m pip install -r requirements-bench.txt
python -m drive_bi.benchmark --output runtime/finops-local.json
```

Le [rapport du banc local](docs/resultats-finops-local.json) correspond à 360 000 lignes synthétiques. Les deux requêtes produisent exactement les mêmes 28 lignes agrégées. Le périmètre filtré retient 7 fichiers sur 180, soit 58 213 octets compressés éligibles contre 1 088 819. Avec cette taille de données et ce disque, la variante partitionnée est plus lente. Les chiffres renseignent la taille compressée des fichiers candidats et la durée locale. Les octets facturés et les slot-ms doivent être relevés sur les jobs BigQuery réels.

## Préparer un pilote

Comparer les résultats à la préparation et aux relevés de stock sur les mêmes jours. Calibrer la tolérance de fraîcheur par source avant d’alerter les équipes. Suivre les retards d’ingestion, le taux de rapprochement, les écarts résolus et le coût des requêtes à volume et résultats comparables.
