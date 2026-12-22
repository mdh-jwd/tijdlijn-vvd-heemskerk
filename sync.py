#!/usr/bin/env python3
"""Haalt de VVD-stukken uit het openbare raadsregister van Heemskerk en schrijft data.json.

Draait vanzelf via .github/workflows/bijwerken.yml. Alleen standaard Python nodig.
Eigen titels, uitleg en links naar nieuwsartikelen staan in teksten.json (niet verplicht:
zonder eigen tekst krijgt een stuk vanzelf een titel en een standaardzin).
"""
import html, json, re, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path

HIER = Path(__file__).parent
API = "https://api.notubiz.nl/organisations/2026/modules/{}/items?format=json&version=1.17.0"  # 2026 = nummer van Heemskerk bij Notubiz
SITE = "https://heemskerk.raadsinformatie.nl/modules/"
VANAF, FRACTIE = "2026-04-01", "VVD"
MODULES = {6: "6/Moties%20en%20amendementen/", 4: "4/Raadsvragen/", 19: "19/Raads-%20en%20commissievoorstellen/"}
SOORT = {"motie": "Motie", "amendement": "Amendement", "schriftelijke vraag": "Schriftelijke vraag",
         "technische vraag": "Technische vraag", "initiatiefvoorstel": "Initiatiefvoorstel"}
NAAM = {"GroenLinks-PvdA": "PRO Heemskerk"}  # fractie heet sinds 2026 PRO Heemskerk

def haal(module):
    vraag = urllib.request.Request(API.format(module), headers={"User-Agent": "Tijdlijn VVD Heemskerk (1x per dag)"})
    with urllib.request.urlopen(vraag, timeout=180) as r:
        d = json.load(r)
    if len(d["items"]) < d["pagination"]["total_results"]:
        raise SystemExit(f"Module {module}: niet alle stukken ontvangen")
    return d["items"]

def schoon(x):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(x or "")))).strip()

def velden(item):
    uit = {}
    for a in item["attributes"]:
        w = [schoon((v.get("meta_data") or {}).get("label") or v.get("content")) for v in a["values"] if not v.get("document")]
        uit[a["label"]] = [x for x in w if x]
    return uit

def datum(v, soort):
    """Bij moties en amendementen telt de dag van de laatste raadsvergadering, anders de datum van indiening."""
    if soort in ("Motie", "Amendement"):
        dagen = [f"{j}-{m}-{d}" for t in v.get("Ingediend in", []) for d, m, j in re.findall(r"\(Raadsvergadering[^()]*?(\d\d)-(\d\d)-(\d{4})", t)]
        if dagen: return max(dagen)
    return (v.get("Datum") or [""])[0][:10]

def stemmen(v):
    """Geeft (voor, tegen) als getallen, of 'unaniem', of None."""
    t = " ".join(v.get("Stemverhouding", []))
    if re.search(r"unaniem|algemene stemmen", t, re.I): return "unaniem"
    m = re.search(r"voor\D{0,4}(\d+)\D+?tegen\D{0,4}(\d+)", t, re.I)
    return ('unaniem' if m[2] == '0' else (int(m[1]), int(m[2]))) if m else None

def status(v, stem):
    s = " ".join(v.get("Status", []))
    k = s.lower()
    if k.startswith("aangenomen"): return "Aangenomen"
    if k in ("verworpen", "afgewezen"): return "Verworpen"
    if k == "staat open": return "In behandeling"
    if "afgehandeld" in k and stem:  # het register vervangt na afhandeling 'Aangenomen'; de stemming geeft de uitslag
        if stem == "unaniem" or stem[0] > stem[1]: return "Aangenomen"
        if stem[0] < stem[1]: return "Verworpen"
    if "afgehandeld" in k: return "Afgehandeld"
    return s or "In behandeling"

PARTIJ = r"(?:VVD|HL|HvH|HVH|CDA|D66|FvD|PRO|Heemskerk Lokaal|Hart voor Heemskerk)"
def titel(t):
    """Maakt van 'M5.4 Motie VVD HVH D66 FvD over inzicht ...' de titel 'Inzicht ...'."""
    k = re.sub(r"^[MA]\.?\s?\d+(\.\d+)*\.?\s+", "", t)
    k = re.sub(r"^(Motie|Amendement|Schriftelijke vragen|Technische vragen|Initiatiefvoorstel)\b\s*", "", k, flags=re.I)
    k = re.sub(r"^([MA]?\.?\d+(\.\d+)*)\s+", "", k)
    k = re.sub(r"^VADO\b:?\s*", "", k, flags=re.I)
    k = re.sub(rf"^(?:{PARTIJ}\b[\s.,]*(?:en\s+)?)+", "", k)
    k = re.sub(r"^(over|mbt|inzake|aan het college over)\s+", "", k, flags=re.I).strip(" .:")
    return k[:1].upper() + k[1:] if len(k) > 3 else t

def en(x): return x[0] if len(x) == 1 else ", ".join(x[:-1]) + " en " + x[-1]

def zin(soort, st, samen):
    met = f"Samen met {en(samen)} diende de VVD" if samen else "De VVD diende"
    stel = f"Samen met {en(samen)} stelde de VVD" if samen else "De VVD stelde"
    if soort == "Motie": a = met + " deze motie in. Met een motie vraagt de raad het college om iets te doen."
    elif soort == "Amendement": a = met + " dit amendement in. Een amendement verandert een voorstel."
    elif soort == "Initiatiefvoorstel": a = met + " dit voorstel in. Met een initiatiefvoorstel komt de raad zelf met een plan."
    elif soort == "Technische vraag": a = stel + " technische vragen. Die gaan over feiten en cijfers."
    else: a = stel + " schriftelijke vragen. Het college moet daar in het openbaar op antwoorden."
    return a + {"Aangenomen": " De raad stemde voor.", "Verworpen": " De raad stemde tegen.", "Beantwoord": " Het college heeft geantwoord."}.get(st, "")

def maak(item, module, teksten):
    v = velden(item)
    soort = SOORT.get(schoon((v.get("Type") or [""])[0]).lower())
    ruw = (v.get("Onderwerp") or v.get("Omschrijving") or [""])[0]
    if not soort or item.get("confidential") or item.get("permission_group") != "public": return None
    if module == 19:
        # Alleen het initiatiefvoorstel zelf telt, niet het procesvoorstel van de raad over de behandeling ervan
        if soort != "Initiatiefvoorstel": return None
        bron = " ".join(v.get("Afzender", []) + [ruw])
        if not re.search(rf"\b{FRACTIE}\b", bron) and str(item["id"]) not in teksten:
            print(f"Let op: initiatiefvoorstel {item['id']} ({ruw}) noemt de VVD niet. Hoort het erbij? Zet het nummer in teksten.json.")
            return None
        fracties = [FRACTIE] + [f for f in ("Heemskerk Lokaal", "Hart voor Heemskerk", "Forum voor Democratie", "PRO Heemskerk", "D66", "CDA") if f in bron]
    else:
        fracties = [NAAM.get(f, f) for f in v.get("Fractie(s)", [])]
        if FRACTIE not in fracties: return None
    d = datum(v, soort)
    if d < VANAF: return None
    samen = [f for f in fracties if f != FRACTIE]
    stem = stemmen(v)
    if module == 19:
        b = " ".join(v.get("Besluit", [])).lower()
        st = "Verworpen" if "verworpen" in b else "Aangenomen" if re.search("aangenomen|vastgesteld", b) else "In behandeling"
    else: st = status(v, stem)
    eigen = teksten.get(str(item["id"]), {})
    return {"id": item["id"], "datum": d, "soort": soort, "kenmerk": (v.get("Kenmerk") or [""])[0], "status": st,
            "titel": eigen.get("titel") or titel(ruw), "officieel": ruw, "tekst": eigen.get("tekst") or zin(soort, st, samen),
            "indieners": v.get("Indiener(s)", []) or eigen.get("indieners", []), "fracties": [FRACTIE] + samen,
            "stemming": "Unaniem" if stem == "unaniem" else f"{stem[0]} voor, {stem[1]} tegen" if stem else "",
            "beantwoord": (v.get("Datum beantwoording") or [""])[0][:10], "stuk": f"{SITE}{MODULES[module]}{item['id']}", "artikel": eigen.get("artikel", "")}

def main(haal=haal, map=HIER):
    teksten = json.loads((map / "teksten.json").read_text("utf-8"))
    stukken = [s for m in MODULES for i in haal(m) if (s := maak(i, m, teksten))]
    stukken.sort(key=lambda s: (s["datum"], s["id"]), reverse=True)
    doel = map / "data.json"
    oud = len(json.loads(doel.read_text("utf-8"))["stukken"]) if doel.exists() else 0
    if not stukken or len(stukken) < oud - 3:  # rem: bij een storing blijft de laatste goede versie staan
        raise SystemExit(f"Gestopt: {len(stukken)} stukken gevonden, eerder {oud}. data.json is niet gewijzigd.")
    doel.write_text(json.dumps({"bijgewerkt": datetime.now(timezone.utc).isoformat(timespec="minutes"), "stukken": stukken}, ensure_ascii=False, indent=1), "utf-8")
    print(len(stukken), "stukken")
if __name__ == "__main__": main()
