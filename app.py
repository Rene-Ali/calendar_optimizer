# app.py
import uuid
import os
from datetime import datetime, timedelta, time, date
from dateutil import tz
from typing import Optional

import pandas as pd
import streamlit as st

# ---- Provider (offline-fähig)
from providers.weather import open_meteo_hourly, clothing_advice
from providers.geocode import latlon_for_location

# ---- Google Calendar / Auth (dein bestehendes Setup)
from auth import get_calendar_service
from gcal import list_events, patch_event_time, insert_event

# ---- Optimizer / Travel (dein Modul; optimize_with_focus optional)
try:
    from optimizer_pandas import build_df, optimize_with_focus, add_travel_blocks_for_day
    HAS_OPTIMIZER = True
except ImportError:
    from optimizer_pandas import build_df, add_travel_blocks_for_day
    HAS_OPTIMIZER = False

# ---- Regeln (deine Klassen)
from rules import Weights, WorkSchedule, FocusBlockConfig

# =========================
# App Setup
# =========================
TZ = tz.gettz("Europe/Vienna")
st.set_page_config(page_title="Kalender Optimizer – Dashboards, Zeit & Alerts", page_icon="🗓️", layout="wide")
st.title("🗓️ Kalender Optimizer – Dashboards, Zeit & Alerts")

# =========================
# Helpers / State
# =========================
def _now() -> datetime:
    return datetime.now(TZ)

def gen_id(prefix="log") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"

def ensure_state():
    # Zeiterfassung (pro Event-ID)
    if "time_logs" not in st.session_state:
        st.session_state.time_logs = pd.DataFrame(
            columns=["id","event_id","started_at","minutes","note"]
        )
    # Schätzungen (Soll-Zeit pro Event-ID)
    if "estimates" not in st.session_state:
        st.session_state.estimates = {}  # dict[event_id] = minutes(int)
    # Timer (lokal)
    if "timer" not in st.session_state:
        st.session_state.timer = {"running": False, "event_id": None, "start_time": None}
    # Optimierungs-Ergebnis
    if "opt_result" not in st.session_state:
        st.session_state.opt_result = None
    # Wetter-UI
    if "weather_loc" not in st.session_state:
        st.session_state.weather_loc = "Wien"

def minutes_logged_for(event_id: str, logs_df: pd.DataFrame) -> int:
    if logs_df.empty or not event_id:
        return 0
    return int(logs_df.loc[logs_df["event_id"] == event_id, "minutes"].sum())

def merged_metrics(df_events: pd.DataFrame, logs_df: pd.DataFrame, estimates_map: dict) -> pd.DataFrame:
    """
    Fügt zu Event-DF Spalten hinzu:
    - estimated_min, logged_min, remaining_min, overrun_min, progress
    """
    if df_events.empty:
        return df_events.assign(
            estimated_min=0, logged_min=0, remaining_min=0, overrun_min=0, progress=0.0
        )

    df = df_events.copy()
    # Soll aus Map (falls nicht vorhanden -> 0)
    df["estimated_min"] = df["id"].map(lambda x: int(estimates_map.get(str(x), 0)))
    # Ist aus Logs
    df["logged_min"] = df["id"].map(lambda x: minutes_logged_for(str(x), logs_df))
    # Abgeleitet
    df["remaining_min"] = (df["estimated_min"] - df["logged_min"]).clip(lower=0)
    df["overrun_min"] = (df["logged_min"] - df["estimated_min"]).clip(lower=0)
    # Progress (0..1)
    est_nonzero = df["estimated_min"].replace(0, pd.NA)
    df["progress"] = (df["logged_min"] / est_nonzero).fillna(0.0).clip(upper=1.0)
    return df

def rushhour_note(tmin: datetime, tmax: datetime, mode: str) -> str:
    """Einfache Rushhour-Erkennung: 08–10 & 16–18 lokale Zeit."""
    if mode not in ("driving", "transit"):
        return "Für Fuß- oder Radwege keine besonderen Verzögerungen erwartet."
    hours = set()
    cur = tmin
    while cur <= tmax:
        h = cur.hour
        if 8 <= h < 10 or 16 <= h < 18:
            hours.add(h)
        cur += timedelta(hours=1)
    if hours:
        return "Heute voraussichtlich mehr Verkehr zu Stoßzeiten (08–10 & 16–18). Es wurde zusätzlicher Weg-Puffer eingeplant."
    return "Keine ausgeprägten Stoßzeiten im gewählten Zeitraum. Standard-Puffer wird genutzt."

# =========================
# Seiteneinstellungen (Top)
# =========================
sandbox = st.checkbox("Sandbox-Modus (nur Simulation, keine Änderungen schreiben)", value=True)
top = st.columns(5)
with top[0]:
    start_date = st.date_input("Start", _now().date())
with top[1]:
    days = st.number_input("Zeitraum (Tage)", min_value=1, max_value=30, value=7)
with top[2]:
    calendar_id = st.text_input("Calendar ID", "primary")
with top[3]:
    travel_mode = st.selectbox("Reisemodus", ["driving", "walking", "bicycling", "transit"], index=0)
with top[4]:
    buffer_min = st.number_input("Puffer vor/nach Events (Min.)", 0, 60, 10, 5)

# Arbeitszeiten & Regeln
st.subheader("Arbeitszeiten & Regeln")
col_rules = st.columns(4)
with col_rules[0]:
    wstart = st.time_input("Arbeit beginnt", value=time(9,0))
with col_rules[1]:
    wend = st.time_input("Arbeit endet", value=time(17,0))
with col_rules[2]:
    att = st.slider("Gewichtung: Teilnehmerzahl", 0.0, 5.0, 1.5, 0.1)
with col_rules[3]:
    kwb = st.slider("Gewichtung: Schlüsselwörter", 0.0, 5.0, 1.0, 0.1)
lp  = st.slider("Strafe für lange Termine", 0.0, 3.0, 0.5, 0.1)
ext_lock = st.checkbox("Events mit >1 Teilnehmern nicht verschieben (lock)", value=True)
lock_kw = st.text_input("Lock-Keywords (Komma)", "fix,deadline,arzt,flug")
prio_kw = st.text_input("Prioritäts-Keywords (Komma)", "review,deadline,important,board")

schedule = WorkSchedule(start=wstart, end=wend)
weights = Weights(
    attendees=att,
    keyword_boost=kwb,
    long_penalty=lp,
    external_lock=ext_lock,
    lock_keywords=tuple(k.strip().lower() for k in lock_kw.split(",") if k.strip())
)
keywords = [k.strip().lower() for k in prio_kw.split(",") if k.strip()]

# Focus-Blöcke
st.subheader("Auto-Focus-Blöcke")
with st.expander("Deep Work", expanded=True):
    dw_enabled = st.checkbox("Deep Work aktiv", value=True)
    dw_dur = st.number_input("Dauer (Minuten)", 15, 480, 120, 15)
    dw_daily = st.number_input("Max. Blöcke pro Tag", 0, 4, 1)
    dw_morning = st.checkbox("Vormittag bevorzugt (09:00–12:00)", value=True)

with st.expander("Admin/Orga", expanded=False):
    ad_enabled = st.checkbox("Admin aktiv", value=True)
    ad_dur = st.number_input("Dauer Admin (Minuten)", 15, 240, 30, 5)
    ad_daily = st.number_input("Max. Admin-Blöcke pro Tag", 0, 4, 1)
    ad_evening = st.checkbox("Nachmittag bevorzugt (13:00–17:00)", value=True)

focus_blocks = []
if dw_enabled:
    pref = [(time(9,0), time(12,0))] if dw_morning else []
    focus_blocks.append(FocusBlockConfig(
        summary="Deep Work", color_id="11",
        duration_min=int(dw_dur), daily_max_blocks=int(dw_daily),
        preferred_windows=pref
    ))
if ad_enabled:
    pref = [(time(13,0), time(17,0))] if ad_evening else []
    focus_blocks.append(FocusBlockConfig(
        summary="Admin/Orga", color_id="7",
        duration_min=int(ad_dur), daily_max_blocks=int(ad_daily),
        preferred_windows=pref
    ))

# Verschieberegeln
mv = st.checkbox("Niedrig priorisierte Termine verschieben", value=True)
mv_day = st.checkbox("Nur innerhalb desselben Tages verschieben", value=True)

# Verbindung
ensure_state()
service = None
if not sandbox:
    if st.button("Google Calendar verbinden / aktualisieren"):
        st.session_state["service"] = get_calendar_service()
        st.success("Verbunden.")
service = st.session_state.get("service") if not sandbox else None

# =========================
# Events laden
# =========================
t_min = datetime.combine(start_date, time(0,0), tzinfo=TZ)
t_max = t_min + timedelta(days=int(days))

if sandbox and not service:
    st.info("Sandbox aktiv. Zum Laden echter Events: Sandbox deaktivieren und verbinden.")
    demo = st.checkbox("Demo-Daten verwenden", value=True)
    if demo:
        data = [
            dict(id="e1", summary="Team Weekly", start=t_min.replace(hour=10), end=t_min.replace(hour=11),
                 attendees=5, location="Stephansplatz 1, Wien", status="confirmed"),
            dict(id="e2", summary="Fokus Coding", start=t_min.replace(hour=13), end=t_min.replace(hour=14),
                 attendees=0, location="Mariahilfer Straße 10, Wien", status="confirmed"),
            dict(id="e3", summary="Kunde Review", start=(t_min+timedelta(days=1)).replace(hour=11), end=(t_min+timedelta(days=1)).replace(hour=12),
                 attendees=3, location="Praterstraße 15, Wien", status="tentative"),
            dict(id="e4", summary="1:1", start=(t_min+timedelta(days=2)).replace(hour=15), end=(t_min+timedelta(days=2)).replace(hour=16),
                 attendees=2, location="Seestadt Aspern, Wien", status="confirmed"),
        ]
        df = pd.DataFrame([{
            "id": d["id"], "summary": d["summary"],
            "start": pd.to_datetime(d["start"]), "end": pd.to_datetime(d["end"]),
            "duration_min": int((d["end"]-d["start"]).total_seconds()//60),
            "attendees": d["attendees"], "all_day": False, "status": d.get("status",""),
            "raw": d
        } for d in data])
        df["day"] = df["start"].dt.date
        df["keywords"] = df["summary"].str.lower()
    else:
        df = pd.DataFrame(columns=["id","summary","start","end","duration_min","attendees","all_day","status","raw","day","keywords"])
else:
    if not service:
        st.stop()
    items = list_events(service, t_min, t_max, calendar_id=calendar_id)
    df = build_df(items)

st.write(f"Geladene Termine: **{len(df)}**")
st.dataframe(df[["summary","start","end","duration_min","attendees","status"]], use_container_width=True)

# =========================
# Wetter & Outfit-Tipp
# =========================
st.subheader("Wetter & Outfit-Tipp")
wcol1, wcol2 = st.columns([2,1])
with wcol1:
    st.session_state.weather_loc = st.text_input("Ort (Adresse oder 'lat,lon')", st.session_state.weather_loc)
with wcol2:
    use_first_event_loc = st.checkbox("Ort aus erstem Termin heute übernehmen", value=False)

if use_first_event_loc and not df.empty:
    today = _now().date()
    c = df[df["start"].dt.date == today]
    cand = c if not c.empty else df
    loc = None
    for row in cand.sort_values("start").itertuples(index=False):
        raw = row.raw if isinstance(row.raw, dict) else {}
        loc = raw.get("location")
        if loc:
            break
    if loc:
        st.session_state.weather_loc = loc
        st.info(f"Ort übernommen: {loc}")
    else:
        st.warning("Kein Ort in den Terminen gefunden – Eingabefeld wird verwendet.")

if st.button("Wetter laden"):
    ll = latlon_for_location(st.session_state.weather_loc)
    if not ll:
        st.error("Ort konnte nicht geokodiert werden. Bitte Adresse oder 'lat,lon' eingeben.")
    else:
        lat, lon = ll
        data = open_meteo_hourly(lat, lon)  # offline-Stub
        hourly = data.get("hourly", {})
        temps = hourly.get("temperature_2m", [])
        precs = hourly.get("precipitation", [])
        winds = hourly.get("wind_speed_10m", [])
        if not temps or not precs or not winds:
            st.warning("Keine Wetterdaten verfügbar.")
        else:
            window = 6
            n = min(window, len(temps), len(precs), len(winds))
            t_mean = sum(temps[:n]) / n
            p_max = max(precs[:n])
            w_mean = sum(winds[:n]) / n
            tip = clothing_advice(t_mean, p_max, w_mean)
            st.success(f"{tip}  –  Ø {t_mean:.1f}°C, max {p_max:.1f} mm/h, Ø Wind {w_mean:.1f} m/s")
            hours_show = min(12, len(temps), len(precs), len(winds))
            wdf = pd.DataFrame({
                "Stunde +": list(range(hours_show)),
                "Temp (°C)": [round(x, 1) for x in temps[:hours_show]],
                "Niederschlag (mm/h)": [round(x, 2) for x in precs[:hours_show]],
                "Wind (m/s)": [round(x, 1) for x in winds[:hours_show]],
            })
            st.dataframe(wdf, use_container_width=True)

# =========================
# Verkehr (Rushhour)
# =========================
st.subheader("Verkehr & Puffer-Hinweis")
st.info(rushhour_note(t_min, t_max, travel_mode))

# =========================
# Optimierung (Travel / Focus)
# =========================
def _fallback_travel_only(df_in: pd.DataFrame) -> dict:
    creates: list[dict] = []
    for _, day_df in df_in.groupby(df_in["start"].dt.date, sort=True):
        tb = add_travel_blocks_for_day(day_df, travel_mode=travel_mode, leave_buffer_min=int(buffer_min))
        creates.extend(tb)

    prev_rows = []
    # Original
    for row in df_in.itertuples(index=False):
        prev_rows.append({
            "summary": row.summary,
            "start": pd.to_datetime(row.start),
            "end": pd.to_datetime(row.end),
            "duration_min": int((row.end - row.start).total_seconds()//60),
            "attendees": int(row.attendees or 0),
            "locked": False,
            "score": 0,
            "id": getattr(row, "id", None)
        })
    # Travel
    for c in creates:
        prev_rows.append({
            "summary": c["summary"],
            "start": pd.to_datetime(c["start"]),
            "end": pd.to_datetime(c["end"]),
            "duration_min": int(c["duration_min"]),
            "attendees": 0,
            "locked": True,
            "score": 9999,
            "id": None
        })
    preview_df = pd.DataFrame(prev_rows)
    if not preview_df.empty:
        preview_df = preview_df.sort_values("start").reset_index(drop=True)
    return {"preview_df": preview_df, "moves": [], "create": creates}

if st.button("Optimierung vorschlagen"):
    if HAS_OPTIMIZER:
        try:
            result = optimize_with_focus(  # type: ignore
                events=df["raw"].apply(lambda r: r if isinstance(r, dict) else {}).tolist(),
                travel_mode=travel_mode,
                leave_buffer_min=int(buffer_min)
            )
            if isinstance(result, dict) and "preview_df" in result:
                st.session_state["opt_result"] = result
            else:
                prev = []
                for row in df.itertuples(index=False):
                    prev.append({
                        "summary": row.summary,
                        "start": pd.to_datetime(row.start),
                        "end": pd.to_datetime(row.end),
                        "duration_min": int((row.end - row.start).total_seconds()//60),
                        "attendees": int(row.attendees or 0),
                        "locked": False,
                        "score": 0,
                        "id": getattr(row, "id", None)
                    })
                for c in (result or []):
                    prev.append({
                        "summary": c["summary"],
                        "start": pd.to_datetime(c["start"]),
                        "end": pd.to_datetime(c["end"]),
                        "duration_min": int(c["duration_min"]),
                        "attendees": 0,
                        "locked": True,
                        "score": 9999,
                        "id": None
                    })
                preview_df = pd.DataFrame(prev).sort_values("start") if prev else pd.DataFrame()
                st.session_state["opt_result"] = {"preview_df": preview_df, "moves": [], "create": result or []}
        except TypeError:
            st.session_state["opt_result"] = _fallback_travel_only(df)
    else:
        st.session_state["opt_result"] = _fallback_travel_only(df)

res = st.session_state.get("opt_result")
if res:
    st.subheader("Vorschau (Plan)")
    prev = res["preview_df"]
    if isinstance(prev, pd.DataFrame) and not prev.empty:
        prev_show = prev.copy()
        prev_show["start"] = prev_show["start"].dt.strftime("%Y-%m-%d %H:%M")
        prev_show["end"] = prev_show["end"].dt.strftime("%Y-%m-%d %H:%M")
        st.dataframe(prev_show[["summary","start","end","duration_min","attendees","locked","score"]], use_container_width=True)
    else:
        st.info("Keine Änderungen/Vorschläge.")

# =========================
# Tabs: Dashboard / Events / Zeiterfassung / Berichte
# =========================
tab_dash, tab_events, tab_time, tab_reports = st.tabs(["📊 Dashboard", "📅 Events", "⏱️ Zeiterfassung", "📈 Berichte"])

# ---------- Dashboard
with tab_dash:
    # Metriken-View mit Soll/Ist/Overrun
    events_metrics = merged_metrics(df, st.session_state.time_logs, st.session_state.estimates)

    # KPI-Karten
    total = len(events_metrics)
    done_like = int((events_metrics["status"].astype(str).str.lower() == "confirmed").sum())
    overdue = int(((events_metrics["end"].dt.date < _now().date()) & (events_metrics["status"].astype(str).str.lower() != "cancelled")).sum())
    est_sum = int(events_metrics["estimated_min"].sum())
    log_sum = int(events_metrics["logged_min"].sum())
    col = st.columns(5)
    col[0].metric("Events (gesamt)", total)
    col[1].metric("Bestätigt", done_like)
    col[2].metric("Überfällig", overdue)
    col[3].metric("Ist-Zeit (min)", log_sum)
    col[4].metric("Soll-Zeit (min)", est_sum)

    # Alarme
    st.subheader("Alarme")
    today = _now().date()
    soon_mask = (events_metrics["end"].dt.date.between(today, today + timedelta(days=2)))
    overdue_df = events_metrics[(events_metrics["end"].dt.date < today)]
    soon_df = events_metrics[soon_mask]
    overruns_df = events_metrics[events_metrics["overrun_min"] > 0]

    if overdue_df.empty and soon_df.empty and overruns_df.empty:
        st.success("Keine akuten Alarme 🚀")
    else:
        if not overdue_df.empty:
            st.error("⏰ Überfällig (Ende < heute)")
            st.dataframe(overdue_df[["summary","start","end","estimated_min","logged_min","overrun_min"]], use_container_width=True)
        if not soon_df.empty:
            st.warning("🔔 Bald fällig (≤ 2 Tage)")
            st.dataframe(soon_df[["summary","start","end","estimated_min","logged_min","remaining_min"]], use_container_width=True)
        if not overruns_df.empty:
            st.info("📈 Soll-Zeit überschritten")
            st.dataframe(overruns_df[["summary","start","end","estimated_min","logged_min","overrun_min"]], use_container_width=True)

    # Top Zeitfresser
    st.subheader("Top Zeitfresser (geloggte Minuten)")
    top = events_metrics.sort_values("logged_min", ascending=False).head(10)
    st.dataframe(top[["summary","start","end","logged_min","estimated_min","overrun_min"]], use_container_width=True)

# ---------- Events (Schätzungen bearbeiten)
with tab_events:
    st.subheader("Events & Schätzungen (Soll-Zeit)")
    m = merged_metrics(df, st.session_state.time_logs, st.session_state.estimates)
    show_cols = ["id","summary","start","end","duration_min","estimated_min","logged_min","remaining_min","overrun_min","status"]
    st.dataframe(m[show_cols].sort_values("start"), use_container_width=True)

    st.markdown("### Soll-Zeit setzen/ändern")
    with st.form("set_estimate", clear_on_submit=False):
        col1, col2, col3 = st.columns([3,1,1])
        with col1:
            event_id_sel = st.selectbox("Event wählen", ["--"] + df["id"].astype(str).tolist(), index=0)
        with col2:
            est_min = st.number_input("Soll (Min.)", min_value=0, max_value=10_000, value=60, step=15)
        with col3:
            submitted = st.form_submit_button("Speichern")
        if submitted and event_id_sel != "--":
            st.session_state.estimates[str(event_id_sel)] = int(est_min)
            st.success(f"Soll-Zeit gesetzt für {event_id_sel}: {est_min} Min.")

# ---------- Zeiterfassung
with tab_time:
    st.subheader("Zeit erfassen")
    # Event-Auswahl
    ev_df = df[["id","summary","start","end"]].copy()
    ev_df["label"] = ev_df.apply(lambda r: f'{r["summary"]} | {r["start"].strftime("%Y-%m-%d %H:%M")}', axis=1)
    labels = ["--"] + ev_df["label"].tolist()
    label2id = {"--": None}
    label2id.update({row["label"]: row["id"] for _, row in ev_df.iterrows()})

    t1, t2, t3 = st.columns([3,1,1])
    with t1:
        sel_label = st.selectbox("Event", labels, index=0)
    with t2:
        minutes = st.number_input("Minuten", min_value=1, max_value=600, value=30, step=5)
    with t3:
        note = st.text_input("Notiz", value="")

    c1, c2 = st.columns(2)
    with c1:
        if st.button("➕ Log speichern", use_container_width=True) and label2id[sel_label]:
            new = dict(id=gen_id(), event_id=str(label2id[sel_label]), started_at=_now(), minutes=int(minutes), note=note)
            st.session_state.time_logs = pd.concat([st.session_state.time_logs, pd.DataFrame([new])], ignore_index=True)
            st.success("Zeit erfasst.")

    with c2:
        if not st.session_state.timer["running"]:
            if st.button("▶️ Timer starten", use_container_width=True) and label2id[sel_label]:
                st.session_state.timer = {"running": True, "event_id": str(label2id[sel_label]), "start_time": _now()}
        else:
            if st.button("⏹️ Timer stoppen", use_container_width=True):
                started = st.session_state.timer["start_time"]
                elapsed = int((_now() - started).total_seconds() // 60)
                if elapsed > 0 and st.session_state.timer["event_id"]:
                    new = dict(id=gen_id(), event_id=st.session_state.timer["event_id"], started_at=started, minutes=elapsed, note=note or "Timer")
                    st.session_state.time_logs = pd.concat([st.session_state.time_logs, pd.DataFrame([new])], ignore_index=True)
                    st.success(f"Timer gespeichert: {elapsed} Min.")
                st.session_state.timer = {"running": False, "event_id": None, "start_time": None}

    st.markdown("### Logs (aktueller Zeitraum)")
    logs_view = st.session_state.time_logs.copy()
    logs_view["date"] = pd.to_datetime(logs_view["started_at"]).dt.date
    logs_view = logs_view[(logs_view["date"] >= t_min.date()) & (logs_view["date"] <= t_max.date())]
    st.dataframe(logs_view.sort_values("started_at", ascending=False)[["event_id","started_at","minutes","note"]], use_container_width=True)

# ---------- Berichte
with tab_reports:
    st.subheader("Berichte & Dashboards")
    rep = merged_metrics(df, st.session_state.time_logs, st.session_state.estimates)

    if rep.empty:
        st.info("Keine Daten im Zeitraum.")
    else:
        cA, cB = st.columns(2)
        with cA:
            by_day = rep.copy()
            by_day["day"] = by_day["start"].dt.date
            # Minuten nach Tag (Ist / Soll)
            a = by_day.groupby("day")[["estimated_min","logged_min"]].sum().reset_index()
            st.write("**Zeit nach Tag (Soll/Ist, min)**")
            st.dataframe(a, use_container_width=True)

        with cB:
            by_kw = rep.copy()
            by_kw["kw_project"] = by_kw["raw"].apply(lambda r: (r or {}).get("location","") or "—")
            proj = by_kw.groupby("kw_project")[["estimated_min","logged_min","overrun_min"]].sum().reset_index().rename(columns={"kw_project":"Ort/Projekt (aus location)"})
            st.write("**Zeit nach Ort/Projekt (min)**")
            st.dataframe(proj, use_container_width=True)

        cC, cD = st.columns(2)
        with cC:
            # Top offene (Restzeit)
            top_open = rep[rep["end"] >= _now()].sort_values("remaining_min", ascending=False).head(10)
            st.write("**Top offene Termine (Restzeit)**")
            st.dataframe(top_open[["summary","start","end","estimated_min","logged_min","remaining_min"]], use_container_width=True)
        with cD:
            # Große Abweichungen
            big_err = rep[rep["overrun_min"] >= 30].sort_values("overrun_min", ascending=False).head(10)
            st.write("**Große Abweichungen (Ist > Soll)**")
            st.dataframe(big_err[["summary","start","end","estimated_min","logged_min","overrun_min"]], use_container_width=True)

# =========================
# Änderungen anwenden (Google Calendar)
# =========================
if res and not sandbox:
    moves = res.get("moves", [])
    creates = res.get("create", [])
    if st.button("Änderungen anwenden (Google Calendar)"):
        for m in moves:
            patch_event_time(st.session_state["service"], m["id"], m["new_start"], m["new_end"], calendar_id=calendar_id)
        for c in creates:
            insert_event(st.session_state["service"], c["summary"], c["start"], c["end"], calendar_id=calendar_id, color_id=c.get("color_id"))
        st.success("Änderungen angewendet.")

if sandbox:
    st.info("Sandbox aktiv – keine Schreibzugriffe.")
