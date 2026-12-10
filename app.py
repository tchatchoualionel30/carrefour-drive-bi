from __future__ import annotations

from datetime import date
import os
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from drive_bi import Warehouse, demo_batches
from extract import incidents_csv, kpis_csv

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("DRIVE_DEMO_DB", ROOT / "runtime" / "drive.sqlite3"))
COLORS = {"rupture": "#ae392f", "flux_perime": "#9a5706", "ecart_stock": "#694bb6", "stock_inconnu": "#64708a"}
STATES = {
    "rupture": "Rupture observée",
    "flux_perime": "Flux de stock périmé",
    "ecart_stock": "Écart stock / préparation",
    "stock_inconnu": "Stock inconnu",
}
SCENARIOS = {
    "Promotion · rupture et flux périmé": "incident",
    "Lot invalide · recette bloquante": "invalide",
    "Correction tardive du stock": "reprise",
    "Rejeu du chargement initial": "baseline",
}

st.set_page_config(page_title="Pilotage du Drive", layout="wide")
st.html("""<style>
[data-testid="stMainBlockContainer"] {max-width: 1280px; padding-top: 1.65rem;}
[data-testid="stMetric"] {
  border: 1px solid #dce5f2; border-radius: 12px; padding: 14px 16px; background: #fff;
}
[data-testid="stMetricLabel"] p {line-height: 1.25; color: #23395d;}
.drive-hero {
  padding: 24px 28px 20px; border-radius: 14px; color: #fff;
  background: linear-gradient(110deg, #10275c, #1d4287 73%, #273d82);
  border-left: 5px solid #ffb387; margin: 0 0 14px;
}
.drive-hero h1 {
  font-size: clamp(1.7rem, 3.2vw, 2.45rem); color: #fff; padding: 0 0 6px; margin: 0;
}
.drive-hero p {color: #e3ecff; margin: 0; font-size: .99rem;}
@media (max-width: 640px) {.drive-hero {padding: 20px 19px;}}
</style>
<header class="drive-hero">
  <h1>Pilotage du Drive</h1>
  <p>Disponibilité, préparation et fiabilité des données · Démonstration sur données fictives</p>
</header>""")


def integer(value) -> str:
    return f"{value:,}".replace(",", " ")


def ratio(value) -> str:
    return f"{value:.1%}".replace(".", ",").replace("%", " %")


def init_warehouse() -> Warehouse:
    warehouse = Warehouse(DATABASE)
    if not warehouse.has_publish():
        warehouse.publish(demo_batches()["baseline"])
    return warehouse


def filters(warehouse: Warehouse) -> dict:
    dims = warehouse.dimensions()
    start, end = date.fromisoformat(dims["start"]), date.fromisoformat(dims["end"])
    left, middle, right = st.columns([1.15, 1, 1])
    period = left.date_input("Période", value=(start, end), min_value=start, max_value=end, format="DD/MM/YYYY",
                             key=f"period_{start}_{end}")
    stores = dims["store_labels"]
    store = middle.selectbox("Drive", [None, *dims["stores"]],
                             format_func=lambda code: stores.get(code, code) if code else "Tous les Drives")
    category = right.selectbox("Rayon", [None, *dims["categories"]],
                               format_func=lambda value: value or "Tous les rayons")
    if len(period) != 2:
        st.info("Sélectionne les deux dates de la période.")
        st.stop()
    return {"start": period[0].isoformat(), "end": period[1].isoformat(), "store": store, "category": category}


def history_stamp(warehouse: Warehouse) -> str:
    latest = next((run for run in warehouse.history() if run["status"] == "published"), None)
    return f"Version publiée {latest['version']} · {latest['batch']}" if latest else "Aucune version publiée"


def chart_theme(chart: alt.Chart):
    return chart.configure_view(stroke=None).configure_axis(
        domainColor="#dce5f0", labelColor="#425271", titleColor="#34466a", gridColor="#e9eef8",
    ).configure_legend(labelColor="#334765", titleColor="#334765")


def render_performance(warehouse: Warehouse) -> None:
    st.caption(history_stamp(warehouse))
    scope = filters(warehouse)
    rows = warehouse.kpis(**scope)
    if not rows:
        st.info("Aucune commande préparée pour cette sélection.")
        return
    fields = ("ordered_units", "picked_units", "substituted_units", "unfulfilled_units")
    totals = {key: sum(row[key] for row in rows) for key in fields}
    ordered = totals["ordered_units"]
    served = totals["picked_units"] + totals["substituted_units"]
    labels = st.columns(4)
    labels[0].metric("Unités commandées", integer(ordered))
    labels[1].metric("Taux de service", ratio(served / ordered if ordered else 0),
                     help="Unités d’origine et unités substituées servies, divisées par les unités commandées.")
    labels[2].metric("Unités substituées", integer(totals["substituted_units"]))
    labels[3].metric("Unités non servies", integer(totals["unfulfilled_units"]))

    daily = pd.DataFrame(rows).groupby("date", as_index=False)[list(fields)].sum()
    daily["date"] = pd.to_datetime(daily["date"])
    daily["Taux de service"] = (daily.picked_units + daily.substituted_units) / daily.ordered_units
    daily["Taux à l'identique"] = daily.picked_units / daily.ordered_units
    rates = daily.melt(id_vars=["date"], value_vars=["Taux de service", "Taux à l'identique"],
                       var_name="Indicateur", value_name="Valeur")

    chart, state = st.columns([1.7, 1])
    with chart:
        st.subheader("Service par date de commande")
        trend = alt.Chart(rates).mark_line(point=True, strokeWidth=2.4).encode(
            x=alt.X("date:T", title=None, axis=alt.Axis(format="%d/%m", labelAngle=0, tickCount=7)),
            y=alt.Y("Valeur:Q", title=None, scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%")),
            color=alt.Color("Indicateur:N", scale=alt.Scale(
                domain=["Taux de service", "Taux à l'identique"], range=["#164a98", "#b8642e"],
            ), legend=alt.Legend(orient="bottom", title=None)),
            tooltip=[alt.Tooltip("date:T", title="Jour", format="%d/%m/%Y"), "Indicateur:N",
                     alt.Tooltip("Valeur:Q", title="Taux", format=".1%")],
        ).properties(height=240)
        st.altair_chart(chart_theme(trend), use_container_width=True, theme=None)
    with state:
        st.subheader("Lignes à examiner")
        events = warehouse.incidents(**scope)
        counts = [{"État": label, "Lignes": sum(e["state"] == key for e in events), "Code": key}
                  for key, label in STATES.items()]
        bars = alt.Chart(pd.DataFrame(counts)).mark_bar(cornerRadiusEnd=3, size=20).encode(
            x=alt.X("Lignes:Q", title=None, axis=alt.Axis(tickMinStep=1)),
            y=alt.Y("État:N", title=None, sort=list(STATES.values()), axis=alt.Axis(labelLimit=180)),
            color=alt.Color("Code:N", scale=alt.Scale(domain=list(COLORS), range=list(COLORS.values())), legend=None),
            tooltip=["État:N", "Lignes:Q"],
        ).properties(height=240)
        st.altair_chart(chart_theme(bars), use_container_width=True, theme=None)

    st.subheader("Résultats par Drive et par rayon")
    names = warehouse.dimensions()["store_labels"]
    by_store = pd.DataFrame(rows).groupby(["store", "category"], as_index=False)[list(fields)].sum()
    by_store["Drive"] = by_store["store"].map(names).fillna(by_store["store"])
    by_store["Service"] = ((by_store.picked_units + by_store.substituted_units) / by_store.ordered_units) * 100
    table = by_store.rename(columns={"category": "Rayon", "ordered_units": "Commandées", "picked_units": "À l’identique",
                                     "substituted_units": "Substituées", "unfulfilled_units": "Non servies"})
    st.dataframe(
        table[["Drive", "Rayon", "Commandées", "À l’identique", "Substituées", "Non servies", "Service"]],
        column_config={"Service": st.column_config.ProgressColumn("Service", min_value=0, max_value=100, format="%.1f %%")},
        hide_index=True,
    )
    st.download_button("Télécharger les KPI (CSV)", kpis_csv(rows), "drive_kpis.csv", "text/csv")


def render_incidents(warehouse: Warehouse) -> None:
    st.caption(history_stamp(warehouse))
    scope = filters(warehouse)
    chosen = st.selectbox("Type d’écart", [None, *STATES],
                          format_func=lambda key: STATES[key] if key else "Tous les écarts")
    events = [row for row in warehouse.incidents(**scope) if chosen is None or chosen == row["state"]]
    if not events:
        st.info("Aucun écart pour cette sélection.")
        return
    stores = warehouse.dimensions()["store_labels"]
    st.caption(f"{len(events)} ligne(s) · Stock observé au moment de la commande et horodatage du flux.")
    st.dataframe(
        [{"Jour": event["date"], "Drive": stores.get(event["store"], event["store"]),
          "Référence": event["sku"], "Produit": event["product"], "État": STATES.get(event["state"], event["state"]),
          "Stock observé": event.get("stock"), "Non servies": event["unfulfilled_units"],
          "Âge du stock (min)": event.get("freshness_minutes"), "Ligne": event["order_line"]}
         for event in events],
        hide_index=True,
    )
    names = {f"{event['order_line']} · {event['product']}": event for event in events}
    selection = st.selectbox("Consulter la preuve", names)
    event = names[selection]
    with st.container(border=True):
        st.markdown(f"**{STATES.get(event['state'], event['state'])} · {event['sku']}**")
        st.write(f"Quantités · {event['ordered_units']} commandée(s), {event['picked_units']} servie(s) à l’identique, "
                 f"{event['substituted_units']} substituée(s), {event['unfulfilled_units']} non servie(s).")
        trace = [
            {"Événement": key, "Horodatage ou valeur": value}
            for key, value in [("Commande", event.get("ordered_at")), ("Réception de la ligne", event.get("recorded_at")),
                               ("Observation stock", event.get("stock_at")), ("Promotion", event.get("promotion"))]
            if value is not None
        ]
        st.dataframe(trace, hide_index=True)
    st.download_button("Télécharger les écarts (CSV)", incidents_csv(events), "drive_incidents.csv", "text/csv")


def render_recette(warehouse: Warehouse) -> None:
    st.caption(history_stamp(warehouse))
    st.subheader("Rejouer les lots de démonstration")
    left, right = st.columns([1, 1])
    scenario = left.radio("Lot à charger", list(SCENARIOS))
    batch = demo_batches()[SCENARIOS[scenario]]
    left.write(batch.description)
    if left.button("Charger et contrôler le lot", type="primary"):
        st.session_state.run_result = warehouse.publish(batch)
    with right:
        result = st.session_state.get("run_result")
        if result is None:
            st.info("Lance un lot pour afficher la décision de publication.")
        elif result["status"] == "blocked":
            st.error(f"Recette bloquée · version {result['version']} maintenue.")
        elif result.get("replayed"):
            st.info(f"Rejeu reconnu · version {result['version']} préservée.")
        else:
            st.success(f"Version {result['version']} publiée.")
        if result and result.get("issues"):
            st.dataframe(
                [{"Règle": issue["rule"], "Niveau": "Bloquant" if issue["severity"] == "error" else "Avertissement",
                  "Nombre": issue["count"], "Contrôle": issue["detail"]} for issue in result["issues"]],
                hide_index=True,
            )

    history = warehouse.history()
    st.subheader("Historique des contrôles")
    st.dataframe(
        [{"Lot": run["batch"], "Décision": {"published": "Publié", "blocked": "Bloqué", "replayed": "Rejoué"}.get(
            run["status"], run["status"]), "Version disponible": run["version"], "Lignes": run["rows"],
          "Contrôles signalés": len(run.get("issues", [])), "Date du traitement": run["at"]}
         for run in history],
        hide_index=True,
    )


def main() -> None:
    warehouse = init_warehouse()
    page = st.segmented_control("Navigation", ["Performance", "Écarts et fraîcheur", "Recette et publication"],
                               default="Performance", label_visibility="collapsed")
    if page == "Écarts et fraîcheur":
        render_incidents(warehouse)
    elif page == "Recette et publication":
        render_recette(warehouse)
    else:
        render_performance(warehouse)


if __name__ == "__main__":
    main()
