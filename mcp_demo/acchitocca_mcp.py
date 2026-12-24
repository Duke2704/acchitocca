"""
Acchitocca MCP Server (stdio)
Espone due tool MCP sul database Cloud Firestore di acchitocca-62b45:
- leggi_classifica_casa(house_id)
- invia_avviso_anonimo(house_id, contenuto)

Richiede la variabile d'ambiente:
  GOOGLE_APPLICATION_CREDENTIALS=<percorso al file firebase-key.json>
"""

import firebase_admin
from firebase_admin import firestore
from mcp.server.fastmcp import FastMCP

firebase_admin.initialize_app()
db = firestore.client()

mcp = FastMCP("acchitocca-firebase")


@mcp.tool()
def leggi_classifica_casa(house_id: str) -> list[dict]:
    """Restituisce la classifica dei coinquilini di una casa Acchitocca ordinata per punti."""
    snap = db.collection("houses").document(house_id.upper()).get()
    if not snap.exists:
        return [{"errore": f"Casa {house_id} non trovata"}]
    members = (snap.to_dict() or {}).get("members", {})
    classifica = [
        {
            "username": m["username"],
            "credito": m.get("credito", 0),
            "striscia": m.get("striscia", 0),
        }
        for m in members.values()
    ]
    return sorted(classifica, key=lambda x: x["credito"], reverse=True)


@mcp.tool()
def invia_avviso_anonimo(house_id: str, contenuto: str) -> str:
    """Invia un messaggio anonimo (max 100 caratteri) nella bacheca della casa."""
    testo = contenuto.strip()[:100]
    if not testo:
        return "Errore: messaggio vuoto"
    db.collection("houses").document(house_id.upper()).collection("messages").add({
        "contenuto": testo,
        "data": firestore.SERVER_TIMESTAMP,
    })
    return f"Messaggio anonimo inviato in bacheca ({house_id.upper()}): '{testo}'"


if __name__ == "__main__":
    mcp.run()
