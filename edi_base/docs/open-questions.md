# Öppna frågor — meddelandekön (message-delivery-queue)

> Överförda från design.md:ens *Open Questions* (2026-12-23).
> Beslutade frågor står kvar med sitt svar; öppna är markerade **ÖPPEN**.

## 1. Ska `account.move.send` starta ett utskick via kön redan i denna ändring?

**Beslutad (D15):** ja för batch (`account.move.send.batch.wizard` lägger
kuvertet i kön, `queue_state='queued'`); enkel manuell sändning skickar
direkt. Kvar: kopplingen är generisk (`account.move._queue_delivery_envelopes`)
och aktiveras när en kanaladapter (Kivra/Billo) finns.

## 2. Ska händelseloggen tvättas (retention) efter X år, eller sparas alltid?

**ÖPPEN.** Loggen är bokföringsunderlag (sparas sannolikt alltid), men ingen
retention-policy är beslutad. `cron.task.log` har 90 dagars retention —
händelseloggen har ingen.

## 3. Ska `delivery_state` visas för klienter via portal, eller bara internt?

**ÖPPEN.** Projektionen finns på `account.move` (internt). Portal är inte
beslutad.

## 4. Ska `cron.task`-raden vara en per transport eller en gemensam?

**Beslutad (D4):** en gemensam (`edi_envelope_queue`) som loopar alla
transporter. Per transport blir aktuellt när en långsam transport blockerar
(en arbetare per transport).

## 5. Ska fellistan vara en egen meny under Fakturor eller en filtervy?

**Beslutad (7b.3 / D18):** egen meny (`EDI → Envelope Failed`) över samma vy
som kuvertlistan, filtrerad på `queue_state = 'failed'`.

## 6. Kvar att göra utanför ändringen

- Deploy till drift (ingen modul är installerad i `account18` — bara i
  `account18_test`).
- Bryggmodulen `l10n_se_kivra_edi` (uppgift 7.1) är blockerad: modulen
  `l10n_se_kivra` finns inte i `/usr/share/odoo-l10n_se` på den här maskinen.
- `edi_peppol`/`edi_gs1` XML-parsning: `defusedxml` (D21) är infört i
  `edi_base`; drivrutinerna har egna ändringar och rörs inte här.
