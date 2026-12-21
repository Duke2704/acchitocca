"""
Piano di Collaudo — Test unitari tradotti da ACCHITOCCA.pdf (pp. 80-81)
Verifica il Pattern State, il Pattern Strategy, il calcolo Malus/Bonus e il Periodo Off.
"""

import unittest
from datetime import date

from main import (
    AttivitaDaSvolgere,
    AttivitaDominio,
    AttivitaInDelega,
    AttivitaProposta,
    GenerazioneDinamica,
    GenerazioneStandard,
    UtenteDominio,
    ViolazioneRequisitoException,
    esegui_routine_settimanale,
)


class TestAcchitoccaCollaudo(unittest.TestCase):
    def test_aggiungi_malus_dimezza_peso_attivita(self):
        """Test p. 80: AggiungiMalus_DimezzaPesoAttivita"""
        utente = UtenteDominio(uid="u1", username="filippo", credito=20)
        utente.aggiungi_malus(10)
        self.assertEqual(utente.credito, 15)

    def test_completa_attivita_in_delega_restituisce_meta_peso_come_bonus(self):
        """Test p. 80: CompletaAttivitaInDelega_RestituisceMetaPesoComeBonus"""
        attivita = AttivitaDominio("a1", "Pulizia bagno", peso=8, stato=AttivitaInDelega())
        bonus = attivita.completa()
        self.assertEqual(bonus, 4)

    def test_delega_con_credito_negativo_lancia_eccezione(self):
        """Test p. 80: DelegaConCreditoNegativo_LanciaEccezione (R3NF)"""
        utente = UtenteDominio(uid="u1", username="luigi", credito=-3)
        attivita = AttivitaDominio(
            "a1", "Buttare plastica", peso=6, stato=AttivitaDaSvolgere(), assegnata_a="u1"
        )
        with self.assertRaises(ViolazioneRequisitoException):
            attivita.delega(utente)

    def test_completa_attivita_su_stato_proposta_lancia_eccezione(self):
        """Test p. 80: CompletaAttivita_SuAttivitaInStatoProposta_LanciaEccezione"""
        attivita = AttivitaDominio("a1", "Pulizia finestre", peso=10, stato=AttivitaProposta())
        with self.assertRaises(NotImplementedError):
            attivita.completa()

    def test_vota_attivita_su_stato_da_svolgere_lancia_eccezione(self):
        """Test p. 80-81: VotaAttivita_SuAttivitaInStatoDaSvolgere_LanciaEccezione"""
        attivita = AttivitaDominio("a1", "Lavare piatti", peso=5, stato=AttivitaDaSvolgere())
        with self.assertRaises(NotImplementedError):
            attivita.vota("u1", True)

    def test_accetta_delega_propria_lancia_eccezione(self):
        """Vincolo p. 39: non è possibile accettare la delega di un'attività proposta da sé stessi"""
        utente = UtenteDominio(uid="u1", username="mario", credito=10)
        attivita = AttivitaDominio(
            "a1", "Sanitari", peso=10, stato=AttivitaInDelega(), delegata_da="u1"
        )
        with self.assertRaises(ViolazioneRequisitoException):
            attivita.accetta_delega(utente)

    def test_generazione_dinamica_premium_assegna_a_chi_ha_meno_credito(self):
        """R4NF (p. 67): in modalità PREMIUM chi ha credito più basso riceve l'attività più pesante"""
        u_alto = UtenteDominio(uid="u1", username="giovanna", credito=100)
        u_basso = UtenteDominio(uid="u2", username="luigi", credito=-10)
        strategia = GenerazioneDinamica()
        calendario = strategia.genera(
            utenti=[u_alto, u_basso],
            attivita_approvate=[{"id": "t1", "nome": "Pulizia Bagno", "peso": 10, "frequenza": 1}],
            lunedi_settimana=date(2026, 12, 21),
        )
        self.assertEqual(len(calendario), 1)
        self.assertEqual(calendario[0]["assegnataAUid"], "u2")

    def test_utente_offline_escluso_da_calendario_e_senza_malus(self):
        """R6NF & R8NF: utente offline escluso dall'assegnazione e senza malus"""
        u_attivo = UtenteDominio(uid="u1", username="filippo", credito=20, striscia=3)
        u_offline = UtenteDominio(
            uid="u2",
            username="mario",
            credito=20,
            striscia=3,
            periodo_off_inizio="2026-12-20",
            periodo_off_fine="2026-12-28",
        )
        res = esegui_routine_settimanale(
            modalita="STANDARD",
            utenti=[u_attivo, u_offline],
            attivita_settimana_scorsa=[
                {
                    "nome": "Spazzatura",
                    "peso": 10,
                    "stato": "da_svolgere",
                    "assegnataAUid": "u2",
                    "scadenza": "2026-12-21",
                }
            ],
            attivita_approvate=[{"id": "t1", "nome": "Lavare piatti", "peso": 5, "frequenza": 2}],
            lunedi_nuova_settimana=date(2026, 12, 21),
        )
        # Mario offline non perde punti e non perde la striscia
        mario_out = next(u for u in res["utentiAggiornati"] if u["uid"] == "u2")
        self.assertEqual(mario_out["credito"], 20)
        self.assertEqual(mario_out["striscia"], 3)
        # Nel nuovo calendario tutte le attività vanno solo a Filippo
        for item in res["calendario"]:
            self.assertEqual(item["assegnataAUid"], "u1")


if __name__ == "__main__":
    unittest.main()
