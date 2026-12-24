"""
Client / Host AI di esempio per Acchitocca MCP Server.
Collega Gemini (google-genai) al server MCP locale (acchitocca_mcp.py) via stdio.

Prima di eseguire, imposta nel terminale:
  $env:GEMINI_API_KEY = "LA_TUA_CHIAVE_AI_STUDIO"
  $env:GOOGLE_APPLICATION_CREDENTIALS = "C:\percorso\firebase-key.json"
  $env:HOUSE_ID = "CODICE8C"  # il codice a 8 caratteri della tua casa Acchitocca
"""

import asyncio
import os
import sys
from pathlib import Path

from google import genai
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER_SCRIPT = str(Path(__file__).with_name("acchitocca_mcp.py"))
HOUSE_ID = os.environ.get("HOUSE_ID", "ZAMB26AB")

client = genai.Client()  # legge GEMINI_API_KEY dall'ambiente

server_params = StdioServerParameters(
    command=sys.executable,
    args=[SERVER_SCRIPT],
    env=dict(os.environ),  # passa GOOGLE_APPLICATION_CREDENTIALS al server MCP
)


async def main() -> None:
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            prompt = (
                f"Controlla la classifica della casa {HOUSE_ID} su Acchitocca "
                "e invia un breve avviso anonimo simpatico in bacheca "
                "(massimo 100 caratteri) per motivare chi è ultimo in classifica."
            )

            response = await client.aio.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=genai.types.GenerateContentConfig(
                    tools=[session],
                ),
            )
            print("\n=== RISPOSTA GEMINI ===")
            print(response.text)


if __name__ == "__main__":
    asyncio.run(main())
