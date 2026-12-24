# Formatet `xls:order` — version 1

En kunds inköpsorder som `.xlsx` eller `.csv`. Filen läses av
`edi_xls_order` (via EDI-flödet `edi.envelope` → `edi.message` →
`edi.message.format` `xls:order` → utkast `purchase.order`).

## Ark

### `Order` (krav)

Rubrikrad + en rad per orderrad. Kolumner matchas **på namn** (normaliserade:
gemener, mellanslag → `_`), aldrig på position.

| Kolumn | Typ | Krav | Betydelse |
|---|---|---|---|
| `sku` | text | ja | Kundens artikelnummer (mappas till vår produkt) |
| `qty` | decimal | ja | Antal i angiven enhet (> 0) |
| `price` | decimal | nej | Pris per enhet/förpackning i ordervalutan |
| `description` | text | nej | Fritext (kundens produktnamn) |
| `unit` | text | nej | Förpackningsenhet: `styck`, `kartong`, `paket`, `pall` |
| `units_per_pack` | decimal | nej | Antal enheter per förpackning |
| `delivery_date` | datum | nej | Önskat leveransdatum, `YYYY-MM-DD` |

Okända kolumner ignoreras med en varning (de visas som en notis på ordern).
Saknas `sku` avvisas filen.

### `Header` (nyckel/värde)

| Nyckel | Betydelse |
|---|---|
| `format_version` | `1` (högre version avvisas) |
| `customer_reference` | Kundens orderreferens → `purchase.order.partner_ref` |
| `customer_code` | Kundkod (informativ) |
| `date` | Orderdatum (`YYYY-MM-DD`) → `date_order` |
| `currency` | Valuta (ISO-kod) → `currency_id` |
| `requested_delivery` | Önskat leveransdatum → `date_planned` |
| `note` | Fritext → `notes` |

Saknas `customer_reference` används e-postens ämne eller filnamnet (utan
ändelse) som referens. Helt tom referens är ett fel.

### `Instruktioner` (informativ)

Mallens kolumnlista med typer och beskrivningar. Läses inte vid import.

## Gränser

| Gräns | Värde |
|---|---|
| Högsta `format_version` | 1 |
| Antal rader | 500 |
| Filstorlek | 1 MiB |

## Förpackningsomräkning

Kvantiteten på orderraden är alltid **enheter** (`qty × pack_size`).

1. Enhet i `('', styck, st, stk, pcs, pc, unit, units, each, ea)` → 1 enhet
   per förpackning, ingen varning.
2. Annars `units_per_pack` från raden.
3. Annars kundens mappning (`res.partner.xls.order.sku.pack_size`), om > 1.
4. Annars produktens `product.packaging` (samma namn först, sedan lägsta
   `sequence`) med `purchase=True`.
5. Annars 1,0 **med varning** — aldrig tyst.

`xls_pack_qty`, `xls_pack_size` och `xls_pack_unit` sparas på
`purchase.order.line`.

## SKU-matchning

1. Sparad mappning på kunden (`res.partner.xls.order.sku`) — vinner alltid.
2. Unik `product.product.default_code` lika med SKU:n.
3. Annars omatchad rad: visas i wizardens förhandsgranskning för manuellt
   val; på e-postvägen hoppas raden över och ordern får en notis.

## Prisjämförelse

- Kundpris per enhet = `price / pack_size`.
- Odoo-pris = `product._select_seller(...).price_discounted` (omräknat till
  bolagets valuta).
- Per rad väljs `xls_price_choice` = `po` (standard när kundpris finns) eller
  `odoo`. `po` sätter `price_unit` och nollställer `discount`.
- `xls_price_diff_pack` = `(po_pris − odoo_pris) × pack_size`.

## Dubblettkontroll

1. Samma `payload_hash` på ett annat kuvert som redan importerat till en
   `purchase.order` → den ordern returneras.
2. `(partner_id, company_id, partner_ref)` mot `purchase.order` i
   `draft`/`sent`/`to approve`/`purchase` → den ordern returneras.

## Exempel (CSV, `;`)

```
sku;qty;price;description;unit;units_per_pack;delivery_date
P-100;2;10.00;Skruv 4x40;styck;;2026-01-15
ABC-12;4;30.00;Skruv ask;kartong;12;2026-01-15
```
