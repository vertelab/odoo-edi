Changelog
=========

Credits
=======
Authors
~~~~~~~
* Vertel Sverige AB
Contributors
~~~~~~~~~~~~
* <Fill Your Name Here>
Maintainers
~~~~~~~~~~~
This module is maintained by the Vertel Sverige AB.

You can find this moudle at: <URL-TO-ODOO-APPS>.
This moudle is maintained at: <URL-TO-PUBLIC-GIT>.

Meddelandekö (message-delivery-queue)
=====================================

``edi_base`` äger den enda meddelandekön i ``odoo-edi``. Kuvertet
(``edi.envelope``) bär försändelsen, händelseloggen (``edi.envelope.event``)
bär sanningen och ``cron.task`` (``edi_envelope_queue``, kadens ``min``)
driver kön. Statusen på fakturan är en beräkning ur loggen — aldrig ett fält
någon skriver direkt.

Gränssnittet — fem metoder
--------------------------

Transporttypen (``edi.transport.type``, vald av ``edi.transport.transport_type``)
implementerar:

``resolve(transport, partner, message_types)``
    Är mottagaren nåbar? ``{channel, recipient_key, reachable, detail}``.
``pack(transport, messages)``
    Packa meddelandena till en payload: ``{payload, filename, mimetype}``.
``send(transport, envelope)``
    Skicka kuvertet: ``{provider_ref, events}``. Transporten skriver aldrig
    ``queue_state`` eller ``delivery_state`` — den returnerar händelser.
``poll(transport, envelopes)``
    Hämta händelser för skickade kuvert (``source='poll'``).
``parse_receipt(transport, raw)``
    Översätt en rå kvittens till ``{kind, external_ref, correlation_key}``.

Bygg en kanaladapter
--------------------

1. Skapa en modell ``edi.transport.type.<nyckel>`` som ärver
   ``edi.transport.type`` och implementera metoden du behöver (``pack`` och
   ``send`` är obligatoriska — basen kastar ett tydligt fel).
2. Lägg nyckeln i ``edi.transport.transport_type``-selektionen.
3. Deklarera formatet per meddelandetyp i ``edi.transport.format``
   (``message_type``, ``format``, ``mimetype``, ``max_size``) och
   ``envelope_limit`` på transporten.
4. Lägg kanalen i ``edi.channel`` (``code``, ``requires_public_actor``) och
   koppla transporten med ``channel_id``. Mottagarens kapabilitet
   (``res.partner.delivery.capability``) väljer kanal enligt
   ``res.company.delivery_channel_priority``.

Inbyggda implementationer: ``test`` (loggar, skickar inte) och ``email``
(``mail.mail``/``mail.notification``, SMTP-utfallet kopieras till loggen).
En kanalmodul kan i stället använda kön via en bryggmodul med
``auto_install = ['<kanalmodul>', 'edi_base']``.
