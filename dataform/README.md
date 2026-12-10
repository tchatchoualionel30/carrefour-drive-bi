# Compiler et essayer le workflow BigQuery

La compilation a été vérifiée avec le CLI Dataform 3.0.50. Le graphe comporte trois déclarations, trois assertions bloquantes, une table de faits incrémentale et une vue de restitution. La compilation SQLX vérifie la structure du graphe. Le dry-run BigQuery vérifie les requêtes avec les tables de l’environnement cible.

```sh
cd dataform
pnpm install --frozen-lockfile --ignore-scripts --config.strict-dep-builds=false
pnpm exec dataform compile . --json
```

Le partitionnement porte sur la date de commande UTC. Les commandes sont dédoublonnées selon leur identifiant de ligne et leur version. La jointure d’état prend le dernier relevé disponible dont l’horodatage précède la commande. L’assertion contrôle ses sources avant l’écriture de la table. Pour un rattrapage, fournir la plus ancienne date de commande affectée au paramètre `replay_from`. Un backfill au-delà de cette fenêtre nécessite d’étendre la fenêtre.

## Bac à sable BigQuery

Depuis la racine du dépôt, sur un projet Google Cloud de démonstration ayant une facturation configurée, initialiser les identifiants ADC et utiliser un dataset dédié. Les commandes de préparation créent des tables synthétiques expirant après 24 h. Exécuter avec un compte aux droits limités au projet de démonstration.

```sh
python -m pip install -r requirements-cloud.txt
python -m drive_bi.bigquery_demo --project mon-projet-demo --dataset demo_carrefour_drive_raw seed
python -m drive_bi.bigquery_demo --project mon-projet-demo --dataset demo_carrefour_drive_raw seed-benchmark
python -m drive_bi.bigquery_demo --project mon-projet-demo --dataset demo_carrefour_drive_raw benchmark
python -m drive_bi.bigquery_demo --project mon-projet-demo --dataset demo_carrefour_drive_raw benchmark --execute
```

Le chargement direct part des mêmes fixtures que la démo locale. La commande `python -m drive_bi.bigquery_demo export --output runtime/gcs` produit les trois fichiers JSONL permettant une variante avec dépôt Cloud Storage. Les deux requêtes du benchmark effectuent les mêmes agrégats sur les mêmes données. Le premier passage est un dry-run. Avec `--execute`, le script plafonne ensemble les octets facturables des deux requêtes, désactive leur cache et compare exactement leurs résultats. Il enregistre les octets traités et facturés, le temps de calcul et la durée. L’option `--max-bytes-billed` précède la sous-commande et vaut 128 Mio par défaut. La création et la durée de stockage des tables ont leurs propres coûts.

Pour le workflow Dataform, créer les datasets de sortie `demo_carrefour_drive_bi` et `demo_carrefour_drive_assertions` dans la même région. Initialiser les identifiants du CLI avec `pnpm exec dataform init-creds`, puis appeler le CLI depuis `dataform/`.

```sh
pnpm exec dataform run . --default-database mon-projet-demo --default-location EU --dry-run
pnpm exec dataform run . --default-database mon-projet-demo --default-location EU
```

Le scénario `seed --scenario invalide` peut être chargé dans un nouveau dataset dédié et transmis à Dataform avec `--vars=raw_dataset=demo_carrefour_drive_invalide`. Le moteur local a vérifié la retenue de la dernière publication. L’exécution BigQuery et l’exécution sur des runners GitLab demandent leurs propres accès et restent distinctes des vérifications locales.

- [CLI Dataform](https://docs.cloud.google.com/dataform/docs/use-dataform-cli)
- [Dépendances et assertions](https://docs.cloud.google.com/dataform/docs/dependencies)
- [Dry-run et coût des requêtes BigQuery](https://docs.cloud.google.com/bigquery/docs/running-queries)
