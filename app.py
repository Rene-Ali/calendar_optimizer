import streamlit as st
from datetime import datetime, timedelta, time
from dateutil import tz
import pandas as pd

# Wetter + Geocode (offline)
from providers.weather import open_meteo_hourly, clothing_advice
from providers.geocode import latlon_for_location

from auth import get_calendar_service
from gcal import list_events, patch_event_time, insert_event

# Versuche 'optimize_with_focus' zu importieren; wenn nicht vorhanden, nutzen wir Travel-Fallback.
try:
    from optimizer_pandas import build_df, optimize_with_focus, add_travel_blocks_for_day
    HAS_OPTIMIZER = True
except ImportError:
    from optimizer_pandas import build_df, add_travel_blocks_for_day
    HAS_OPTIMIZER = False

from rules import Weights, WorkSchedule, FocusBlockConfig

TZ = tz.gettz("Europe/Vienna")
st.set_page_config(page_title="Kalender Optimierer (pandas)", page_icon="🗓️", layout="wide")

st.title("🗓️ Kalender Optimierer – pandas + Focus Blöcke")

# --------- Seiteneinstellungen
sandbox = st.checkbox("Sandbox-Modus (nur Simulation, keine Änderungen schreiben)", value=True)
colz = st.columns(4)
with colz[0]:
    start_date = st.date_input("Start", datetime.now(TZ).date())
with colz[1]:
    days = st.number_input("Zeitraum (Tage)", min_value=1, max_value=30, value=7)
with colz[2]:
    calendar_id = st.text_input("Calendar ID", "primary")
with colz[3]:
    travel_mode = st.selectbox("Reisemodus", ["driving", "walking", "bicycling", "transit"], index=0)

# Arbeitszeiten
st.subheader("Arbeitszeiten")
c1, c2 = st.columns(2)
with c1:
    wstart = st.time_input("Start", value=time(9,0))
with c2:
    wend = st.time_input("Ende", value=time(17,0))

schedule = WorkSchedule(start=wstart, end=wend)

# Prioritäten
st.subheader("Prioritäten & Regeln")
att = st.slider("Gewichtung: Teilnehmerzahl", 0.0, 5.0, 1.5, 0.1)
kwb = st.slider("Gewichtung: Schlüsselwörter", 0.0, 5.0, 1.0, 0.1)
lp  = st.slider("Strafe für lange Termine", 0.0, 3.0, 0.5, 0.1)
ext_lock = st.checkbox("Events mit >1 Teilnehmern nicht verschieben (lock)", value=True)
lock_kw = st.text_input("Lock-Keywords (Komma)", "fix,deadline,arzt,flug")
prio_kw = st.text_input("Prioritäts-Keywords (Komma)", "review,deadline,important,board")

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
with st.expander("Deep Work Einstellungen", expanded=True):
    dw_enabled = st.checkbox("Deep Work aktiv", value=True)
    dw_dur = st.number_input("Dauer (Minuten)", 15, 480, 120, 15)
    dw_daily = st.number_input("Max. Blöcke pro Tag", 0, 4, 1)
    dw_morning = st.checkbox("Bevorzugt Vormittag (09:00–12:00)", value=True)

with st.expander("Admin/Orga", expanded=False):
    ad_enabled = st.checkbox("Admin aktiv", value=True)
    ad_dur = st.number_input("Dauer Admin (Minuten)", 15, 240, 30, 5)
    ad_daily = st.number_input("Max. Admin-Blöcke pro Tag", 0, 4, 1)
    ad_evening = st.checkbox("Bevorzugt Nachmittag (13:00–17:00)", value=True)

focus_blocks = []
if dw_enabled:
    pref = [(time(9,0), time(12,0))] if dw_morning else []
    focus_blocks.append(FocusBlockConfig(
        summary="Deep Work",
        color_id="11",          # optional: blau
        duration_min=int(dw_dur),
        daily_max_blocks=int(dw_daily),
        preferred_windows=pref
    ))
if ad_enabled:
    pref = [(time(13,0), time(17,0))] if ad_evening else []
    focus_blocks.append(FocusBlockConfig(
        summary="Admin/Orga",
        color_id="7",           # optional: orange
        duration_min=int(ad_dur),
        daily_max_blocks=int(ad_daily),
        preferred_windows=pref
    ))

# Verschieberegeln
st.subheader("Verschieberegeln")
mv = st.checkbox("Niedrig priorisierte Termine verschieben", value=True)
mv_day = st.checkbox("Nur innerhalb desselben Tages verschieben", value=True)
buffer_min = st.number_input("Puffer vor/nach Events (Minuten)", 0, 60, 10, 5)

# Verbindung
service = None
if not sandbox:
    if st.button("Google Calendar verbinden / aktualisieren"):
        st.session_state["service"] = get_calendar_service()
        st.success("Verbunden.")
service = st.session_state.get("service") if not sandbox else None

# Events laden
t_min = datetime.combine(start_date, time(0,0), tzinfo=TZ)
t_max = t_min + timedelta(days=int(days))

if sandbox and not service:
    st.info("Sandbox aktiv. Zum Laden echter Events: Sandbox deaktivieren und verbinden.")
    demo = st.checkbox("Demo-Daten verwenden", value=True)
    if demo:
        # Kleine Demo-Events
        data = [
            dict(id="e1", summary="Team Weekly", start=t_min.replace(hour=10), end=t_min.replace(hour=11), attendees=5, location="Stephansplatz 1, Wien"),
            dict(id="e2", summary="Fokus Coding", start=t_min.replace(hour=13), end=t_min.replace(hour=14), attendees=0, location="Mariahilfer Straße 10, Wien"),
            dict(id="e3", summary="Kunde Review", start=(t_min+timedelta(days=1)).replace(hour=11), end=(t_min+timedelta(days=1)).replace(hour=12), attendees=3, location="Praterstraße 15, Wien"),
            dict(id="e4", summary="1:1", start=(t_min+timedelta(days=2)).replace(hour=15), end=(t_min+timedelta(days=2)).replace(hour=16), attendees=2, location="Seestadt Aspern, Wien"),
        ]
        df = pd.DataFrame([{
            "id": d["id"], "summary": d["summary"],
            "start": pd.to_datetime(d["start"]), "end": pd.to_datetime(d["end"]),
            "duration_min": int((d["end"]-d["start"]).total_seconds()//60),
            "attendees": d["attendees"], "all_day": False, "status": "",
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
    df = build_df(items)  # erwartet list[dict] -> DataFrame mit start, end, raw,...

st.write(f"Geladene Termine: **{len(df)}**")
st.dataframe(df[["summary","start","end","duration_min","attendees"]], use_container_width=True)

# ----------------- Wetter & Outfit-Tipp -----------------
st.subheader("Wetter & Outfit-Tipp")
col_w1, col_w2 = st.columns([2, 1])
with col_w1:
    weather_loc = st.text_input("Ort (Adresse oder 'lat,lon')", "Wien")
with col_w2:
    use_first_event_loc = st.checkbox("Ort aus erstem Termin heute übernehmen", value=False)

if use_first_event_loc:
    loc_from_event = None
    if not df.empty:
        today = datetime.now(TZ).date()
        today_df = df[df["start"].dt.date == today]
        cand = today_df if not today_df.empty else df
        for row in cand.sort_values("start").itertuples(index=False):
            raw = row.raw if isinstance(row.raw, dict) else {}
            loc_from_event = raw.get("location")
            if loc_from_event:
                break
    if loc_from_event:
        weather_loc = loc_from_event
        st.info(f"Ort übernommen: {weather_loc}")
    else:
        st.warning("Kein Ort in den Terminen gefunden – Eingabefeld wird verwendet.")

if st.button("Wetter laden"):
    ll = latlon_for_location(weather_loc)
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
            window = 6  # nächste 6 Stunden zusammenfassen
            n = min(window, len(temps), len(precs), len(winds))
            t_mean = sum(temps[:n]) / n
            p_max = max(precs[:n])
            w_mean = sum(winds[:n]) / n
            tip = clothing_advice(t_mean, p_max, w_mean)
            st.success(f"{tip}  –  Ø {t_mean:.1f}°C, max {p_max:.1f} mm/h, Ø Wind {w_mean:.1f} m/s")

            # Tabelle der nächsten 12h
            hours_show = min(12, len(temps), len(precs), len(winds))
            wdf = pd.DataFrame({
                "Stunde +": list(range(hours_show)),
                "Temp (°C)": [round(x, 1) for x in temps[:hours_show]],
                "Niederschlag (mm/h)": [round(x, 2) for x in precs[:hours_show]],
                "Wind (m/s)": [round(x, 1) for x in winds[:hours_show]],
            })
            st.dataframe(wdf, use_container_width=True)

# ----------------- Verkehrs-Hinweis (Rushhour) -----------------
st.subheader("Verkehr & Puffer-Hinweis")
def rushhour_note(tmin: datetime, tmax: datetime, mode: str) -> str:
    """Einfache Rushhour-Erkennung im Zeitraum: 08–10 & 16–18 (lokale Zeit)."""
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
        return "Heute voraussichtlich mehr Verkehr zu den Stoßzeiten (08–10 & 16–18). Es wurde zusätzlicher Weg-Puffer eingeplant."
    return "Keine ausgeprägten Stoßzeiten im gewählten Zeitraum. Standard-Puffer wird genutzt."

st.info(rushhour_note(t_min, t_max, travel_mode))

# ----------------- Optimierung / Vorschläge -----------------
def _fallback_travel_only(df_in: pd.DataFrame) -> dict:
    """Fallback, falls kein 'optimize_with_focus' vorhanden ist:
       - Pro Tag Travel-Blöcke zwischen aufeinanderfolgenden Terminen
       - Vorschau = Original + Travel, sortiert
    """
    creates: list[dict] = []
    for _, day_df in df_in.groupby(df_in["start"].dt.date, sort=True):
        tb = add_travel_blocks_for_day(day_df, travel_mode=travel_mode, leave_buffer_min=int(buffer_min))
        creates.extend(tb)

    # Vorschau zusammenbauen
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

    return {
        "preview_df": preview_df,
        "moves": [],     # keine Verschiebungen im Fallback
        "create": creates
    }

if st.button("Optimierung vorschlagen"):
    if HAS_OPTIMIZER:
        try:
            result = optimize_with_focus(  # type: ignore
                events=df["raw"].apply(lambda r: r if isinstance(r, dict) else {}).tolist(),
                travel_mode=travel_mode,
                leave_buffer_min=int(buffer_min)
            )
            # Falls optimize_with_focus ein fertiges Dict liefert:
            if isinstance(result, dict) and "preview_df" in result:
                st.session_state["opt_result"] = result
            else:
                # result ist vermutlich list[dict] mit Travel-Blöcken -> Vorschau bauen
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

    st.subheader("Verschiebungen")
    moves = res.get("moves", [])
    if moves:
        mdf = pd.DataFrame([{
            "summary": m["summary"],
            "old_start": m["old_start"].strftime("%Y-%m-%d %H:%M"),
            "new_start": m["new_start"].strftime("%Y-%m-%d %H:%M"),
            "duration_min": int((m["new_end"]-m["new_start"]).total_seconds()//60),
            "id": m["id"]
        } for m in moves])
        st.dataframe(mdf, use_container_width=True)
    else:
        st.write("Keine Verschiebungen nötig.")

    st.subheader("Neue Focus-Blöcke")
    creates = res.get("create", [])
    if creates:
        cdf = pd.DataFrame([{
            "summary": c["summary"],
            "start": (c["start"].strftime("%Y-%m-%d %H:%M") if hasattr(c["start"], "strftime") else pd.to_datetime(c["start"]).strftime("%Y-%m-%d %H:%M")),
            "end": (c["end"].strftime("%Y-%m-%d %H:%M") if hasattr(c["end"], "strftime") else pd.to_datetime(c["end"]).strftime("%Y-%m-%d %H:%M")),
            "color_id": c.get("color_id", "")
        } for c in creates])
        st.dataframe(cdf, use_container_width=True)
    else:
        st.write("Keine Focus-Blöcke vorgeschlagen.")

    if not sandbox:
        if st.button("Änderungen anwenden (Google Calendar)"):
            # 1) Moves patchen
            for m in moves:
                patch_event_time(st.session_state["service"], m["id"], m["new_start"], m["new_end"], calendar_id=calendar_id)
            # 2) Focus-Blöcke erzeugen
            for c in creates:
                insert_event(st.session_state["service"], c["summary"], c["start"], c["end"], calendar_id=calendar_id, color_id=c.get("color_id"))
            st.success("Änderungen angewendet.")
    else:
        st.info("Sandbox aktiv – keine Schreibzugriffe.")
