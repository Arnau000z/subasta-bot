import requests
import xml.etree.ElementTree as ET
import anthropic
import schedule
import time
import json
import os
import re
import csv
from datetime import datetime
from bs4 import BeautifulSoup

# ── Credenciales ─────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
TELEGRAM_TOKEN    = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_IDS = os.environ.get("TELEGRAM_CHAT_IDS", "").split(",")

# ── Zonas de interés ──────────────────────────────────────────────────────────
ZONAS = [
    "barcelona", "badalona", "hospitalet", "cornellà", "cornella",
    "esplugues", "sant boi", "viladecans", "el prat",
    "vilanova", "sitges", "cubelles", "sant pere de ribes", "garraf",
    "castelldefels", "gavà", "gava", "begues",
    "granollers", "mollet", "parets",
    "mataró", "mataro", "premià", "premia", "masnou",
]

PALABRAS_INTERES = [
    "trastero", "garaje", "parking", "plaza de aparcamiento",
    "vivienda", "piso", "apartamento", "casa", "chalet",
    "finca", "inmueble", "planta",
]

# Tipos a excluir aunque coincidan con PALABRAS_INTERES (inmuebles no residenciales)
PALABRAS_EXCLUIR = [
    "local comercial", "local de negocio",
    "nave industrial", "nave almacén",
    "oficina", "almacén", "almacen",
    "solar", "terreno", "parcela",
]

DEPOSITO_MAX = 1000  # € — no pujar por encima de esto

# ── Rango BOE ─────────────────────────────────────────────────────────────────
ID_MIN      = 9000
ID_REF_MAX  = 11500
FECHA_REF   = datetime(2026, 4, 13)
IDS_POR_DIA = 80

# ── Archivos ──────────────────────────────────────────────────────────────────
VISTOS_FILE     = "boe_vistos.json"
CSV_FILE        = "subastas_interesantes.csv"
GUARDAR_CADA    = 100   # guarda progreso cada N IDs para no perderlo si se cae

# ── Riesgos ───────────────────────────────────────────────────────────────────
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
claude  = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)


# ── Persistencia ──────────────────────────────────────────────────────────────
def cargar_vistos():
    if os.path.exists(VISTOS_FILE):
        with open(VISTOS_FILE, "r") as f:
            data = json.load(f)
        if isinstance(data, list):                          # formato antiguo
            return {"boe_ids": set(data), "subasta_ids": set()}
        return {
            "boe_ids":     set(data.get("boe_ids", [])),
            "subasta_ids": set(data.get("subasta_ids", [])),
        }
    return {"boe_ids": set(), "subasta_ids": set()}

def guardar_vistos(vistos):
    with open(VISTOS_FILE, "w") as f:
        json.dump({
            "boe_ids":     list(vistos["boe_ids"]),
            "subasta_ids": list(vistos["subasta_ids"]),
        }, f)

def guardar_csv(id_sub, titulo, tasacion, deposito, dias, localidad, url, analisis):
    existe = os.path.exists(CSV_FILE)
    with open(CSV_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if not existe:
            w.writerow(["fecha", "id", "titulo", "localidad",
                        "tasacion_eur", "deposito_eur", "dias_restantes", "url", "analisis"])
        w.writerow([
            datetime.now().strftime("%d/%m/%Y %H:%M"),
            id_sub, titulo, localidad,
            f"{tasacion:.0f}" if tasacion else "",
            f"{deposito:.0f}" if deposito else "",
            dias if dias is not None else "",
            url,
            analisis.replace("\n", " | "),
        ])


# ── Telegram ──────────────────────────────────────────────────────────────────
def enviar_telegram(mensaje):
    api_url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    ok = True
    for chat_id in TELEGRAM_CHAT_IDS:
        try:
            r = requests.post(api_url,
                              data={"chat_id": chat_id, "text": mensaje, "parse_mode": "HTML"},
                              timeout=10)
            if r.status_code == 200:
                print(f"   ✅ Telegram → {chat_id}")
            else:
                print(f"   ❌ Telegram error {chat_id}: {r.text[:100]}")
                ok = False
        except Exception as e:
            print(f"   ❌ Telegram error {chat_id}: {e}")
            ok = False
    return ok


# ── BOE XML ───────────────────────────────────────────────────────────────────
def obtener_rango_ids():
    dias_extra = max((datetime.now() - FECHA_REF).days, 0)
    id_max = ID_REF_MAX + (dias_extra * IDS_POR_DIA)
    return ID_MIN, id_max

def consultar_boe_xml(boe_id):
    url = f"https://boe.es/diario_boe/xml.php?id=BOE-B-{datetime.now().year}-{boe_id}"
    try:
        r = requests.get(url, timeout=10, headers=HEADERS)
        if r.status_code != 200 or "<e>" in r.text:
            return None
        root = ET.fromstring(r.content)
        parrafos  = root.findall(".//texto/p")
        texto     = " ".join(p.text or "" for p in parrafos)
        if "subastas.boe.es" not in texto:
            return None

        # Limpiar URL: parar en cualquier carácter que no sea parte de una URL
        urls = re.findall(r'https://subastas\.boe\.es/[^\s<>"\']+', texto)
        if not urls:
            return None
        url_subasta = urls[0].rstrip(".,;)")

        # Extraer ID de subasta (funciona tanto con ds.php?id= como detalleSubasta.php?idSub=)
        m = re.search(r'(SUB-[A-Z]+-\d+-\d+)', url_subasta)
        id_sub = m.group(1) if m else ""

        return {
            "id_sub":       id_sub,
            "boe_id":       boe_id,
            "titulo":       root.findtext(".//metadatos/titulo", ""),
            "departamento": root.findtext(".//metadatos/departamento", ""),
            "url_subasta":  url_subasta,
        }
    except Exception as e:
        print(f"   ⚠️  BOE {boe_id}: {e}")
        return None


# ── Detalle subasta (ver=1 y ver=3) ──────────────────────────────────────────
def _parsear_euros(texto):
    if not texto:
        return None
    m = re.search(r'([\d.,]+)\s*€', texto)
    if not m:
        return None
    try:
        return float(m.group(1).replace(".", "").replace(",", "."))
    except ValueError:
        return None

def _tabla_th_td(soup):
    datos = {}
    for row in soup.find_all("tr"):
        cells = row.find_all(["th", "td"])
        if len(cells) == 2:
            k = cells[0].get_text(strip=True)
            v = cells[1].get_text(strip=True)
            if k:
                datos[k] = v
    return datos

def obtener_detalle_subasta(url_subasta):
    m = re.search(r'(SUB-[A-Z]+-\d+-\d+)', url_subasta or "")
    if not m:
        return {}
    id_sub = m.group(1)
    base   = f"https://subastas.boe.es/detalleSubasta.php?idSub={id_sub}"
    datos  = {"id_sub": id_sub}

    try:
        # VER=1 — datos económicos
        r1 = requests.get(f"{base}&ver=1", timeout=15, headers=HEADERS)
        if r1.status_code == 200:
            s1 = BeautifulSoup(r1.text, "html.parser")
            t1 = _tabla_th_td(s1)

            # Tasación: en JA el valor real está en "Valor subasta" (Tasación = 0)
            tas = _parsear_euros(t1.get("Tasación", ""))
            if not tas or tas == 0.0:
                tas = _parsear_euros(t1.get("Valor subasta", ""))
            datos["tasacion"] = tas
            datos["deposito"] = _parsear_euros(t1.get("Importe del depósito", ""))
            datos["puja_min"] = _parsear_euros(t1.get("Puja mínima", ""))

            # Fecha fin: campo "Fecha de conclusión" (JA) o "Fecha de fin" (NN)
            # Formato: "16-04-2026 18:00:00 CET..." o "16/04/2026"
            fecha_raw = (t1.get("Fecha de conclusión", "")
                         or t1.get("Fecha de fin", "")
                         or t1.get("Fecha fin", ""))
            if fecha_raw:
                mf = re.search(r'(\d{2})[-/](\d{2})[-/](\d{4})', fecha_raw)
                if mf:
                    try:
                        fin = datetime(int(mf.group(3)), int(mf.group(2)), int(mf.group(1)))
                        datos["fecha_fin"]      = fin.strftime("%d/%m/%Y")
                        datos["dias_restantes"] = max((fin - datetime.now()).days, 0)
                        # Marcar como expirada si ya pasó
                        datos["expirada"] = fin < datetime.now()
                    except Exception:
                        pass

            # Estado: si la página menciona que está cerrada
            txt_v1 = s1.get_text(" ").lower()
            datos["activa"] = not any(w in txt_v1 for w in
                                      ("celebrada", "suspendida", "finalizada", "desierta"))

        # VER=3 — bien subastado (y datos económicos en subastas multi-lote)
        r3 = requests.get(f"{base}&ver=3", timeout=15, headers=HEADERS)
        if r3.status_code == 200:
            s3 = BeautifulSoup(r3.text, "html.parser")
            t3 = _tabla_th_td(s3)

            # Multi-lote: ver=1 pone "Ver en cada lote" — los valores reales están en ver=3
            if datos.get("tasacion") is None:
                tas_v3 = _parsear_euros(t3.get("Valor Subasta", ""))
                if not tas_v3 or tas_v3 == 0.0:
                    tas_v3 = _parsear_euros(t3.get("Valor de tasación", ""))
                datos["tasacion"] = tas_v3
            if datos.get("deposito") is None:
                datos["deposito"] = _parsear_euros(t3.get("Importe del depósito", ""))
            if datos.get("puja_min") is None:
                datos["puja_min"] = _parsear_euros(t3.get("Puja mínima", ""))

            datos["tipo_bien"]    = t3.get("Bien", t3.get("Tipo de bien", ""))
            datos["descripcion"]  = t3.get("Descripción", "")
            datos["localidad"]    = t3.get("Localidad", "")
            datos["provincia"]    = t3.get("Provincia", "")
            datos["direccion"]    = t3.get("Dirección", "")
            datos["cod_postal"]   = t3.get("Código Postal", "")
            datos["cargas"]       = t3.get("Cargas", "")
            datos["posesion"]     = t3.get("Situación posesoria", "")
            datos["viv_habitual"] = t3.get("Vivienda habitual", "")

            # Riesgos y positivos basados en campos reales
            cargas_l   = datos["cargas"].lower()
            posesion_l = datos["posesion"].lower()

            riesgos_alto = []
            if any(w in posesion_l for w in ("ocupad", "inquilino", "arrendatario")):
                riesgos_alto.append(f"ocupado · {datos['posesion']}")
            if "subsistente" in cargas_l:
                riesgos_alto.append("cargas subsistentes")

            riesgos_medio = []
            texto_completo = s3.get_text(" ").lower()
            for kw in ("deuda comunidad", "ibi", "embargo", "anotación", "anotacion"):
                if kw in texto_completo:
                    riesgos_medio.append(kw)

            positivos = []
            if datos["cargas"].strip().upper() in ("NO", "0"):
                positivos.append("sin cargas")
            elif "libre" in cargas_l:
                positivos.append("libre de cargas")
            if "sin ocupantes" in posesion_l or "libre" in posesion_l:
                positivos.append("sin ocupantes")

            datos["riesgos_alto"]  = riesgos_alto
            datos["riesgos_medio"] = riesgos_medio
            datos["positivos"]     = positivos

        return datos

    except Exception as e:
        print(f"   ⚠️  Detalle {id_sub}: {e}")
        return {}


# ── Filtros ───────────────────────────────────────────────────────────────────
def es_zona_interes(detalle):
    localidad = detalle.get("localidad", "").lower()
    provincia = detalle.get("provincia", "").lower()
    if "barcelona" in provincia:
        # Dentro de Barcelona provincia filtramos por municipio concreto
        return not localidad or any(z in localidad for z in ZONAS)
    return any(z in localidad or z in provincia for z in ZONAS)

def es_tipo_interes(detalle):
    texto = (detalle.get("tipo_bien", "") + " " + detalle.get("descripcion", "")).lower()
    # Descartar si es claramente un inmueble no residencial
    if any(p in texto for p in PALABRAS_EXCLUIR):
        return False
    return any(p in texto for p in PALABRAS_INTERES)


# ── Claude ────────────────────────────────────────────────────────────────────
def analizar_con_claude(subasta, detalle):
    dep  = detalle.get("deposito")
    tas  = detalle.get("tasacion")
    dias = detalle.get("dias_restantes")

    dep_str  = f"{dep:.0f}€"  if dep  is not None else "desconocido"
    tas_str  = f"{tas:.0f}€"  if tas  is not None else "desconocida"
    dias_str = f"{dias} días" if dias is not None else "desconocido"

    ubicacion = ", ".join(filter(None, [detalle.get("localidad"), detalle.get("provincia")]))
    r_alto    = ", ".join(detalle.get("riesgos_alto",  [])) or "ninguno"
    r_medio   = ", ".join(detalle.get("riesgos_medio", [])) or "ninguno"
    pos_str   = ", ".join(detalle.get("positivos",     [])) or "ninguno"

    try:
        msg = claude.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=400,
            messages=[{"role": "user", "content": f"""Analiza esta subasta judicial española para un inversor principiante que busca comprar para alquilar en Barcelona/Garraf. Depósito máximo disponible: 1000€.

SUBASTA:
Tipo: {detalle.get('tipo_bien', '?')}
Descripción: {detalle.get('descripcion', '?')}
Ubicación: {ubicacion}
Dirección: {detalle.get('direccion', '?')}
Cargas: {detalle.get('cargas', '?')}
Posesión: {detalle.get('posesion', '?')}
Tasación: {tas_str} | Depósito: {dep_str} | Puja mínima: {detalle.get('puja_min', '?')}
Tiempo restante: {dias_str}
Riesgo ALTO detectado: {r_alto}
Riesgo MEDIO detectado: {r_medio}
Positivos: {pos_str}

Responde SOLO en este formato:
🏠 BIEN: [qué es]
📍 UBICACION: [ciudad — SÍ/CERCA/NO zona preferida]
💰 TASACION: {tas_str} | DEPOSITO: {dep_str}
⏳ PLAZO: {dias_str}
⚠️ RIESGO: [BAJO/MEDIO/ALTO] — [motivo breve]
🏘️ ALQUILER: [bajo/medio/alto — por qué]
💡 ACCION: [INVESTIGAR/IGNORAR] — [razón para principiante]"""}]
        )
        return msg.content[0].text
    except Exception as e:
        return f"Error Claude: {e}"


# ── Búsqueda principal ────────────────────────────────────────────────────────
def ejecutar_busqueda():
    print(f"\n{'='*60}")
    print(f"🔍 {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}")
    print(f"{'='*60}")

    vistos    = cargar_vistos()
    id_min, id_max = obtener_rango_ids()
    total_ids = id_max - id_min + 1

    print(f"📋 Escaneando BOE: {id_min} → {id_max}  ({total_ids} IDs)")
    print(f"   Ya procesados: {len(vistos['boe_ids'])} IDs / {len(vistos['subasta_ids'])} subastas\n")

    # Contadores
    c_subastas    = 0   # IDs con subasta encontrada
    c_sin_detalle = 0
    c_zona_tipo   = 0
    c_deposito    = 0
    c_expiradas   = 0
    c_interesantes = 0
    procesados    = 0

    for boe_id in range(id_min, id_max + 1):
        if boe_id in vistos["boe_ids"]:
            continue

        subasta = consultar_boe_xml(boe_id)
        vistos["boe_ids"].add(boe_id)
        procesados += 1

        # Guardar progreso cada N IDs por si se cae
        if procesados % GUARDAR_CADA == 0:
            guardar_vistos(vistos)
            pct = procesados * 100 // total_ids
            print(f"   💾 Progreso: {procesados}/{total_ids} ({pct}%) — subastas: {c_subastas}")

        if not subasta:
            time.sleep(0.2)
            continue

        id_sub = subasta.get("id_sub", "")
        c_subastas += 1
        print(f"   📄 {boe_id} | {subasta['titulo'][:60]}")

        # Saltar si ya se procesó esta subasta (puede aparecer en varios IDs BOE)
        if id_sub and id_sub in vistos["subasta_ids"]:
            continue

        if id_sub:
            vistos["subasta_ids"].add(id_sub)

        # ── Obtener detalle ──────────────────────────────────────────────
        detalle = obtener_detalle_subasta(subasta["url_subasta"])
        if not detalle:
            c_sin_detalle += 1
            time.sleep(0.5)
            continue

        # ── Filtro: subasta no activa ────────────────────────────────────
        if detalle.get("activa") is False:
            c_expiradas += 1
            time.sleep(0.3)
            continue

        # ── Filtro expirada por fecha ────────────────────────────────────
        dias = detalle.get("dias_restantes")
        if detalle.get("expirada") or (dias is not None and dias < 1):
            c_expiradas += 1
            time.sleep(0.3)
            continue

        # ── Filtro zona (obligatorio) ────────────────────────────────────
        if not es_zona_interes(detalle):
            c_zona_tipo += 1
            time.sleep(0.3)
            continue

        # ── Filtro tipo (permisivo: solo si hay datos de tipo) ───────────
        tipo_ok = es_tipo_interes(detalle)
        # Si no hay datos de tipo, dejamos pasar (Claude decidirá)
        if detalle.get("tipo_bien") and not tipo_ok:
            c_zona_tipo += 1
            time.sleep(0.3)
            continue

        # ── Filtro depósito ──────────────────────────────────────────────
        deposito = detalle.get("deposito")
        if deposito is not None and deposito > DEPOSITO_MAX:
            c_deposito += 1
            time.sleep(0.3)
            continue

        # ── ¡Interesante! ────────────────────────────────────────────────
        c_interesantes += 1
        localidad = detalle.get("localidad", "")
        dep_txt   = f"{deposito:.0f}€" if deposito is not None else "?"
        print(f"\n   🎯 [{c_interesantes}] {id_sub}")
        print(f"      {detalle.get('tipo_bien','')} · {localidad}")
        print(f"      Depósito: {dep_txt} | Días: {dias if dias is not None else '?'}")
        if detalle.get("positivos"):
            print(f"      ✅ {', '.join(detalle['positivos'])}")
        if detalle.get("riesgos_alto"):
            print(f"      🚨 {', '.join(detalle['riesgos_alto'])}")

        analisis = analizar_con_claude(subasta, detalle)

        # Badge urgencia
        if dias is not None:
            urgencia = f"🔴 <b>{dias}d</b>" if dias <= 3 else f"🟡 {dias}d" if dias <= 7 else f"🟢 {dias}d"
        else:
            urgencia = "⏳"

        aviso = ""
        if detalle.get("riesgos_alto"):
            aviso += f"\n🚨 <b>ALERTA:</b> {', '.join(detalle['riesgos_alto'])}"
        if detalle.get("positivos"):
            aviso += f"\n✅ <b>POSITIVO:</b> {', '.join(detalle['positivos'])}"

        mensaje = (
            f"🔔 <b>NUEVA SUBASTA</b> {urgencia}"
            f"{aviso}\n\n"
            f"{analisis}\n\n"
            f"🔗 <a href=\"{subasta['url_subasta']}\">Ver subasta</a>\n"
            f"📋 {id_sub} · ⏰ {datetime.now().strftime('%d/%m %H:%M')}"
        )
        enviar_telegram(mensaje)
        guardar_csv(id_sub, subasta.get("titulo", ""),
                    detalle.get("tasacion"), deposito, dias,
                    localidad, subasta["url_subasta"], analisis)
        guardar_vistos(vistos)
        time.sleep(2)

    guardar_vistos(vistos)

    print(f"\n{'='*60}")
    print(f"📊 RESUMEN:")
    print(f"   IDs escaneados:    {procesados}")
    print(f"   Subastas halladas: {c_subastas}")
    print(f"   ❌ Sin detalle:    {c_sin_detalle}")
    print(f"   ❌ Zona/tipo:      {c_zona_tipo}")
    print(f"   ❌ Depósito alto:  {c_deposito}")
    print(f"   ❌ Expiradas:      {c_expiradas}")
    print(f"   ✅ Interesantes:   {c_interesantes}")
    print(f"{'='*60}\n")


# ── Arranque ──────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("🤖 Bot de Subastas BOE")
    print(f"   Rango: {ID_MIN} → {ID_REF_MAX}+ | Depósito máx: {DEPOSITO_MAX}€")
    print(f"   Zonas: {len(ZONAS)} | Tipos: {len(PALABRAS_INTERES)}")
    enviar_telegram(
        f"🤖 <b>Bot iniciado</b>\n"
        f"Escaneando BOE {ID_MIN}→{ID_REF_MAX}+\n"
        f"💰 Depósito máx {DEPOSITO_MAX}€ · 📍 {len(ZONAS)} zonas"
    )
    ejecutar_busqueda()
    schedule.every(6).hours.do(ejecutar_busqueda)
    print("⏰ Próxima búsqueda en 6 horas")
    while True:
        schedule.run_pending()
        time.sleep(60)
