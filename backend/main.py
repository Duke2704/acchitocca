"""
Acchitocca — Backend FastAPI (L2 Server + Pattern State & Strategy)
Implementa la logica di dominio definita in ACCHITOCCA.pdf:
- Pattern State per lo stato delle attività (Proposta, DaSvolgere, InDelega, Svolta)
- Pattern Strategy per la generazione del calendario (Standard vs Dinamica/Premium)
- Routine di inizio settimana (calcolo malus, report settimanale, nuovo calendario)
- Verifica token JWT Firebase (Broker / AuthN)
"""

from __future__ import annotations

import os
import random
from abc import ABC, abstractmethod
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# ==============================================================================
# CONFIGURAZIONE
# ==============================================================================
ALLOWED_ORIGINS = [
    o.strip()
    for o in os.environ.get("ALLOWED_ORIGINS", "https://duke2704.github.io,http://localhost:5500,http://127.0.0.1:5500").split(",")
    if o.strip()
]
FIREBASE_WEB_API_KEY = os.environ.get(
    "FIREBASE_WEB_API_KEY", "AIzaSyCzSj7EOoN9IOHeOE5SsgtVxIa8KyPvTvc"
)
ALLOWED_EMAILS = {
    e.strip().lower()
    for e in os.environ.get(
        "ALLOWED_EMAILS", "filippodelduca04@gmail.com,crocciloso@gmail.com"
    ).split(",")
    if e.strip()
}
GIORNI_SETTIMANA = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]


class ViolazioneRequisitoException(Exception):
    """Eccezione di dominio (cfr. Piano di Collaudo p. 79)."""


# ==============================================================================
# DOMINIO & PATTERN STATE (pp. 61-62, 80-81)
# ==============================================================================
class UtenteDominio:
    def __init__(
        self,
        uid: str,
        username: str,
        credito: int = 0,
        striscia: int = 0,
        periodo_off_inizio: str | None = None,
        periodo_off_fine: str | None = None,
    ):
        self.uid = uid
        self.username = username
        self.credito = credito
        self.striscia = striscia
        self.periodo_off_inizio = periodo_off_inizio
        self.periodo_off_fine = periodo_off_fine

    def aggiorna_credito(self, delta: int) -> None:
        self.credito += delta

    def aggiungi_malus(self, peso_attivita: int) -> int:
        """R17NF (p. 78): sottrae al credito un valore pari a metà del peso."""
        malus = peso_attivita // 2
        self.credito -= malus
        return malus

    def incrementa_striscia(self) -> None:
        self.striscia += 1

    def azzera_striscia(self) -> None:
        self.striscia = 0

    def is_offline_nel_giorno(self, giorno: date) -> bool:
        """R6NF / R8NF: verifica se l'utente è offline in una determinata data."""
        if not self.periodo_off_inizio or not self.periodo_off_fine:
            return False
        try:
            inizio = date.fromisoformat(self.periodo_off_inizio[:10])
            fine = date.fromisoformat(self.periodo_off_fine[:10])
            return inizio <= giorno <= fine
        except ValueError:
            return False


class StatoAttivita(ABC):
    """Classe astratta del Pattern State: di default ogni operazione non ammessa lancia NotImplementedError."""

    def vota_attivita(self, attivita: AttivitaDominio, uid: str, favorevole: bool) -> None:
        raise NotImplementedError("Operazione vota_attivita non ammessa in questo stato.")

    def completa_attivita(self, attivita: AttivitaDominio) -> int:
        raise NotImplementedError("Operazione completa_attivita non ammessa in questo stato.")

    def delega_attivita(self, attivita: AttivitaDominio, utente: UtenteDominio) -> None:
        raise NotImplementedError("Operazione delega_attivita non ammessa in questo stato.")

    def accetta_attivita(self, attivita: AttivitaDominio, utente: UtenteDominio) -> None:
        raise NotImplementedError("Operazione accetta_attivita non ammessa in questo stato.")


class AttivitaProposta(StatoAttivita):
    def vota_attivita(self, attivita: AttivitaDominio, uid: str, favorevole: bool) -> None:
        if uid in attivita.voti:
            raise ViolazioneRequisitoException("L'utente ha già espresso il proprio voto.")
        attivita.voti[uid] = favorevole


class AttivitaDaSvolgere(StatoAttivita):
    def completa_attivita(self, attivita: AttivitaDominio) -> int:
        attivita.stato = AttivitaSvolta()
        return 0  # Nessun bonus extra (solo peso base)

    def delega_attivita(self, attivita: AttivitaDominio, utente: UtenteDominio) -> None:
        # R3NF: utente con credito negativo non può delegare
        if utente.credito < 0:
            raise ViolazioneRequisitoException(
                "Utente con credito negativo non può delegare le proprie attività (R3NF)."
            )
        attivita.delegata_da = utente.uid
        attivita.stato = AttivitaInDelega()


class AttivitaInDelega(StatoAttivita):
    def accetta_attivita(self, attivita: AttivitaDominio, utente: UtenteDominio) -> None:
        if attivita.delegata_da == utente.uid:
            raise ViolazioneRequisitoException(
                "Non è possibile accettare la delega di un'attività proposta da sé stessi."
            )
        attivita.assegnata_a = utente.uid

    def completa_attivita(self, attivita: AttivitaDominio) -> int:
        """R16NF (p. 77): restituisce un bonus pari a metà del peso dell'attività."""
        attivita.stato = AttivitaSvolta()
        return attivita.peso // 2


class AttivitaSvolta(StatoAttivita):
    pass


class AttivitaDominio:
    def __init__(
        self,
        id_attivita: str,
        nome: str,
        peso: int,
        frequenza: int = 1,
        stato: StatoAttivita | None = None,
        assegnata_a: str | None = None,
        delegata_da: str | None = None,
    ):
        self.id_attivita = id_attivita
        self.nome = nome
        self.peso = peso
        self.frequenza = frequenza
        self.stato: StatoAttivita = stato or AttivitaProposta()
        self.assegnata_a = assegnata_a
        self.delegata_da = delegata_da
        self.voti: dict[str, bool] = {}

    def vota(self, uid: str, favorevole: bool) -> None:
        self.stato.vota_attivita(self, uid, favorevole)

    def completa(self) -> int:
        return self.stato.completa_attivita(self)

    def delega(self, utente: UtenteDominio) -> None:
        self.stato.delega_attivita(self, utente)

    def accetta_delega(self, utente: UtenteDominio) -> None:
        self.stato.accetta_attivita(self, utente)


# ==============================================================================
# PATTERN STRATEGY — GENERAZIONE CALENDARIO (p. 67)
# ==============================================================================
class StrategiaGenerazioneCalendario(ABC):
    @abstractmethod
    def genera(
        self,
        utenti: list[UtenteDominio],
        attivita_approvate: list[dict[str, Any]],
        lunedi_settimana: date,
    ) -> list[dict[str, Any]]:
        """Genera le istanze di attività assegnate per la settimana."""


class GenerazioneStandard(StrategiaGenerazioneCalendario):
    """Modalità STANDARD: assegnazione equa pseudo-randomica (escludendo utenti offline)."""

    def genera(
        self,
        utenti: list[UtenteDominio],
        attivita_approvate: list[dict[str, Any]],
        lunedi_settimana: date,
    ) -> list[dict[str, Any]]:
        calendario: list[dict[str, Any]] = []
        utenti_mescolati = utenti.copy()
        random.shuffle(utenti_mescolati)
        idx = 0

        for att in attivita_approvate:
            freq = max(1, min(7, int(att.get("frequenza", 1))))
            giorni_scelti = _distribuisci_giorni(freq)
            for g_offset in giorni_scelti:
                scadenza = lunedi_settimana + timedelta(days=g_offset)
                disponibili = [u for u in utenti_mescolati if not u.is_offline_nel_giorno(scadenza)]
                if not disponibili:
                    assegnatario = None
                else:
                    assegnatario = disponibili[idx % len(disponibili)]
                    idx += 1

                calendario.append({
                    "templateId": att.get("id", ""),
                    "nome": att["nome"],
                    "descrizione": att.get("descrizione", ""),
                    "peso": int(att.get("peso", 5)),
                    "giornoIndice": g_offset,
                    "giornoNome": GIORNI_SETTIMANA[g_offset],
                    "scadenza": scadenza.isoformat(),
                    "assegnataAUid": assegnatario.uid if assegnatario else None,
                    "assegnataAUsername": assegnatario.username if assegnatario else "Non assegnata",
                    "stato": "da_svolgere" if assegnatario else "in_delega",
                    "delegataDaUid": None,
                    "delegataDaUsername": None,
                    "accettataDaDelega": False,
                })
        return calendario


class GenerazioneDinamica(StrategiaGenerazioneCalendario):
    """Modalità PREMIUM (R4NF, p. 67): assegna le attività più pesanti a chi ha credito più basso."""

    def genera(
        self,
        utenti: list[UtenteDominio],
        attivita_approvate: list[dict[str, Any]],
        lunedi_settimana: date,
    ) -> list[dict[str, Any]]:
        calendario: list[dict[str, Any]] = []
        # Traccia un punteggio effettivo provvisorio (credito + carico assegnato nella settimana)
        carico_effettivo: dict[str, float] = {u.uid: float(u.credito) for u in utenti}

        # Ordina le attività dalla più pesante alla più leggera (greedy load balancing)
        attivita_ordinate = sorted(
            attivita_approvate, key=lambda a: int(a.get("peso", 5)), reverse=True
        )

        for att in attivita_ordinate:
            freq = max(1, min(7, int(att.get("frequenza", 1))))
            peso = int(att.get("peso", 5))
            giorni_scelti = _distribuisci_giorni(freq)
            for g_offset in giorni_scelti:
                scadenza = lunedi_settimana + timedelta(days=g_offset)
                disponibili = [u for u in utenti if not u.is_offline_nel_giorno(scadenza)]
                if not disponibili:
                    assegnatario = None
                else:
                    # Chi ha credito+carico più basso prende la mansione
                    assegnatario = min(disponibili, key=lambda u: carico_effettivo[u.uid])
                    carico_effettivo[assegnatario.uid] += peso

                calendario.append({
                    "templateId": att.get("id", ""),
                    "nome": att["nome"],
                    "descrizione": att.get("descrizione", ""),
                    "peso": peso,
                    "giornoIndice": g_offset,
                    "giornoNome": GIORNI_SETTIMANA[g_offset],
                    "scadenza": scadenza.isoformat(),
                    "assegnataAUid": assegnatario.uid if assegnatario else None,
                    "assegnataAUsername": assegnatario.username if assegnatario else "Non assegnata",
                    "stato": "da_svolgere" if assegnatario else "in_delega",
                    "delegataDaUid": None,
                    "delegataDaUsername": None,
                    "accettataDaDelega": False,
                })

        calendario.sort(key=lambda item: item["giornoIndice"])
        return calendario


def _distribuisci_giorni(frequenza: int) -> list[int]:
    """Distribuisce uniformemente 'frequenza' giorni (1..7) tra Lunedì (0) e Domenica (6)."""
    if frequenza >= 7:
        return list(range(7))
    if frequenza == 1:
        return [random.randint(0, 6)]
    passo = 7 / frequenza
    return sorted({min(6, int(round(i * passo))) for i in range(frequenza)})


# ==============================================================================
# ROUTINE INIZIO SETTIMANA (Punti -> Report -> Nuovo Calendario, p. 67)
# ==============================================================================
def esegui_routine_settimanale(
    modalita: Literal["STANDARD", "PREMIUM"],
    utenti: list[UtenteDominio],
    attivita_settimana_scorsa: list[dict[str, Any]],
    attivita_approvate: list[dict[str, Any]],
    lunedi_nuova_settimana: date,
) -> dict[str, Any]:
    utenti_by_uid = {u.uid: u for u in utenti}
    totale_svolte_in_tempo = 0
    totale_considerate = 0
    stats_per_utente: dict[str, dict[str, int]] = {
        u.uid: {"svolte_in_tempo": 0, "totali": 0} for u in utenti
    }

    # 1. Gestione punti e malus (R17NF, R8NF, R19NF)
    for att in attivita_settimana_scorsa:
        uid = att.get("assegnataAUid")
        if not uid or uid not in utenti_by_uid:
            continue
        utente = utenti_by_uid[uid]
        scadenza_str = att.get("scadenza")
        scadenza_date = date.fromisoformat(scadenza_str[:10]) if scadenza_str else lunedi_nuova_settimana

        # R8NF: non sottrae punti a utenti offline
        if utente.is_offline_nel_giorno(scadenza_date):
            continue

        totale_considerate += 1
        stats_per_utente[uid]["totali"] += 1

        if att.get("stato") == "svolta":
            if att.get("inTempo", True):
                totale_svolte_in_tempo += 1
                stats_per_utente[uid]["svolte_in_tempo"] += 1
        else:
            # Non completata entro fine settimana -> malus metà peso + azzera striscia
            utente.aggiungi_malus(int(att.get("peso", 5)))
            utente.azzera_striscia()

    # 2. Generazione Report settimanale (R9F, p. 60-61, 75)
    percentuale_casa = (
        round((totale_svolte_in_tempo / totale_considerate) * 100)
        if totale_considerate > 0
        else 100
    )

    classifica_puntualita: list[tuple[str, int]] = []
    for u in utenti:
        st = stats_per_utente[u.uid]
        if st["totali"] > 0:
            perc = round((st["svolte_in_tempo"] / st["totali"]) * 100)
            classifica_puntualita.append((u.username, perc))

    if classifica_puntualita:
        piu_puntuale = max(classifica_puntualita, key=lambda x: x[1])
        meno_puntuale = min(classifica_puntualita, key=lambda x: x[1])
    else:
        piu_puntuale = ("Nessuno", 0)
        meno_puntuale = ("Nessuno", 0)

    report = {
        "statistica": f"Il {percentuale_casa}% delle attività della scorsa settimana è stato svolto in tempo.",
        "percentuale": percentuale_casa,
        "piuPuntuale": f"{piu_puntuale[0]} ({piu_puntuale[1]}% in tempo)" if classifica_puntualita else "N/D",
        "menoPuntuale": f"{meno_puntuale[0]} ({meno_puntuale[1]}% in tempo)" if classifica_puntualita else "N/D",
        "generatoIl": datetime.now(timezone.utc).isoformat(),
    }

    # 3. Generazione Calendario con Pattern Strategy (Standard vs Premium)
    strategia: StrategiaGenerazioneCalendario = (
        GenerazioneDinamica() if modalita == "PREMIUM" else GenerazioneStandard()
    )
    nuovo_calendario = strategia.genera(utenti, attivita_approvate, lunedi_nuova_settimana)

    return {
        "utentiAggiornati": [
            {"uid": u.uid, "credito": u.credito, "striscia": u.striscia} for u in utenti
        ],
        "report": report,
        "calendario": nuovo_calendario,
    }


# ==============================================================================
# API FASTAPI (L2 SERVER)
# ==============================================================================
app = FastAPI(title="Acchitocca API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


class UtenteInput(BaseModel):
    uid: str
    username: str
    credito: int = 0
    striscia: int = 0
    periodoOffInizio: str | None = None
    periodoOffFine: str | None = None


class RoutineSettimanaleRequest(BaseModel):
    modalita: Literal["STANDARD", "PREMIUM"] = "STANDARD"
    utenti: list[UtenteInput] = Field(default_factory=list)
    attivitaSettimanaScorsa: list[dict[str, Any]] = Field(default_factory=list)
    attivitaApprovate: list[dict[str, Any]] = Field(default_factory=list)
    lunediSettimana: str | None = None


async def verifica_token_firebase(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Accesso richiesto (Bearer token mancante).")
    token = authorization[7:]
    async with httpx.AsyncClient(timeout=10.0) as client:
        res = await client.post(
            f"https://identitytoolkit.googleapis.com/v1/accounts:lookup?key={FIREBASE_WEB_API_KEY}",
            json={"idToken": token},
        )
    if res.status_code != 200:
        raise HTTPException(status_code=401, detail="Token Firebase non valido o scaduto.")
    users = res.json().get("users") or []
    if not users:
        raise HTTPException(status_code=401, detail="Utente non trovato.")
    email = (users[0].get("email") or "").lower()
    if email not in ALLOWED_EMAILS:
        raise HTTPException(status_code=403, detail="Email non presente nella whitelist.")
    return users[0]["localId"]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "acchitocca-backend"}


@app.post("/routine-inizio-settimana")
async def routine_inizio_settimana(
    body: RoutineSettimanaleRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    await verifica_token_firebase(authorization)

    if not body.utenti:
        raise HTTPException(status_code=400, detail="La casa deve avere almeno un utente.")

    lunedi = (
        date.fromisoformat(body.lunediSettimana[:10])
        if body.lunediSettimana
        else _prossimo_o_corrente_lunedi()
    )

    utenti_dom = [
        UtenteDominio(
            uid=u.uid,
            username=u.username,
            credito=u.credito,
            striscia=u.striscia,
            periodo_off_inizio=u.periodoOffInizio,
            periodo_off_fine=u.periodoOffFine,
        )
        for u in body.utenti
    ]

    return esegui_routine_settimanale(
        modalita=body.modalita,
        utenti=utenti_dom,
        attivita_settimana_scorsa=body.attivitaSettimanaScorsa,
        attivita_approvate=body.attivitaApprovate,
        lunedi_nuova_settimana=lunedi,
    )


class MotivaBachecaRequest(BaseModel):
    houseName: str = Field(..., min_length=1, max_length=32)
    classifica: list[dict[str, Any]] = Field(default_factory=list)


@app.post("/ai-motiva-bacheca")
async def ai_motiva_bacheca(
    body: MotivaBachecaRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    await verifica_token_firebase(authorization)

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not gemini_key:
        raise HTTPException(
            status_code=503,
            detail="GEMINI_API_KEY non configurata su Render (Environment Variables).",
        )

    righe = [
        f"- {m.get('username', 'coinquilino')}: {m.get('credito', 0)} PT (striscia {m.get('striscia', 0)})"
        for m in body.classifica[:20]
    ]
    riepilogo = "\n".join(righe) if righe else "Nessun punteggio ancora registrato."

    prompt = (
        f"Sei l'assistente simpatico dell'app Acchitocca per la casa '{body.houseName}'. "
        f"Ecco la classifica attuale dei coinquilini:\n{riepilogo}\n\n"
        "Scrivi UN SOLO breve messaggio anonimo divertente e motivazionale in italiano "
        "da pubblicare in bacheca (MASSIMO 95 caratteri, senza virgolette, puoi usare 1 emoji)."
    )

    async with httpx.AsyncClient(timeout=20.0) as client:
        ai_res = await client.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": gemini_key,
            },
            json={
                "model": "gemini-3.5-flash-lite",
                "input": prompt,
            },
        )

    if ai_res.status_code != 200:
        raise HTTPException(status_code=502, detail="Errore nella risposta del modello Gemini.")

    ai_data = ai_res.json()
    testo = "\n".join(
        c["text"]
        for s in (ai_data.get("steps") or [])
        if s.get("type") == "model_output"
        for c in (s.get("content") or [])
        if c.get("type") == "text" and c.get("text")
    ).strip()

    messaggio = testo.replace("\n", " ").strip(' "\'')[:100]
    if not messaggio:
        raise HTTPException(status_code=502, detail="Nessun testo generato da Gemini.")

    return {"messaggio": messaggio}


def _prossimo_o_corrente_lunedi() -> date:
    oggi = date.today()
    return oggi - timedelta(days=oggi.weekday())
