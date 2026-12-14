# Sound effects (tools/sfx.py sets their levels; scenes and animated cards place them)

All from Epidemic Sound (Pro subscription, channel safelisted), downloaded with
`tools/epidemic_voice.py sfx-get ID --out tools/sfx/NAME.mp3` (no credits). Log each one in the
episode's assets.csv when a Short uses it. Levels are automatic: every file is measured once into
levels.json (`.venv/bin/python tools/sfx.py` prints the table), and a cue only names its role.

| file | Epidemic id | title | used for |
|---|---|---|---|
| whoosh_deep.mp3 | 689b1489-8811-4963-a9af-28187d5c7486 | Swooshes, Whoosh, Deep, Low, Cinematic | Earth opening (dense: trim -4 under speech) |
| whoosh_airy.mp3 | 8a438d3a-c2d2-46ce-b9ed-e7696176fcbb | Swooshes, Whoosh, Classic, Airy | a fast pass (center crossing) |
| whoosh_soft.mp3 | f8576ec3-e1ec-4d36-992e-06f8e5574837 | Swooshes, Whoosh, Soft, Clean | gentle motion |
| swish_fast.mp3 | 93505bfe-e95d-4b5f-96aa-508d405b7013 | Swooshes, Swish, Short, Bright, Fast, Flyby | something shooting past |
| swell.mp3 | fe6b7442-c608-4862-8a85-f94f2d7d7644 | Swooshes, Whoosh, Noisey, Swell, No Tail | a build (tunnel drawing) |
| stone_smash.mp3 | 2b756e5a-58a5-4895-8fc4-3e07d52dbd7a | Rocks, Impact, Stone Smash | rock cracking (first hit at 0.5 s; use from 0.35, len 1.4) |
| boom_deep.mp3 | 2f0a40ab-f23a-4927-a911-1d70459d52e7 | Designed, Boom, Cinematic, Deep, Boom, Impact | the payoff landing, once |
| pop_glass.mp3 | 9da883ac-6b03-4df0-b8e6-cd85c7c926a5 | User Interface, Click, Pops, Glass, UI, Pops | card number landing (spiky: held down by PEAK_OVER) |
| pop_bubbly.mp3 | 7cce069c-4a3a-4746-b5c8-94a653fab587 | User Interface, Click, UI Buttons, Bubbly, Select | card number / label landing |
| pop_confirm.mp3 | 998fe887-42ea-4d38-9fd2-f430d8475bb1 | User Interface, Click, UI Buttons, Confirm, Menu | card number / label landing |
| count_data.mp3 | 78912b61-8d4a-4fd4-a972-5234d7f774d6 | User Interface, Data, Ticks, Text, Loop | card count-up (two stretches: from 0 and 3 s) |
| ticking_fast.mp3 | 695dccc9-4001-4e6c-9e0d-31762b4e0a57 | Clocks, Tick, Antique Desk Clock, Ticking Fast | a running clock (~4.5 ticks/s) |
| marker_short.mp3 | d41f9d10-ad93-40bd-a614-67f7a232c453 | Objects, Writing, Marker Pen, Write On Empty Cardboard Box | a quick marker stroke (circle, cross-out, arrow) |
| marker_long.mp3 | 55b5010e-4354-4de9-9d7f-b3c0e876bf19 | Marker Pen, Write On Empty Cardboard Box 02 | a longer marker line or label being written |
| paper_rustle.mp3 | 7bd99c63-477c-41a9-9c8f-67027ec8e5fc | Paper, Handle, Paper, Wrapping Handle Rustle | a print or note sliding in |
| tape_rip.mp3 | 87cda736-55bf-45ce-990d-c9f6b5858f21 | Sticky Tape, Rip 02 | tape landing on a print |
| riser_trailer.mp3 | e73cb6c2-65a6-45a5-a1c1-f0f71f147839 | Designed, Riser, Trailer Swell, Reverse 01 | trailer build before a reveal (batches 16-17) |
| braam.mp3 | a618da25-9486-4243-a4ba-1a44a0b78796 | Designed, Braam, Big Impact, Heavy, Cinematic, Epic, Braam | trailer hit on the big reveal number |
| hit_low.mp3 | 240e5b47-f13f-49e8-a66a-75720e0a2428 | Designed, Boom, Cinematic Hit, Low Boom | hard cut to a title beat |
| suck_short.mp3 | 14f0f3a4-cc2b-4d8b-b453-49fd070c591d | Swooshes, Whoosh, Short, Deep Reversed, Dry | reverse suck into the silence beat |
| fireball_roar.mp3 | 2e462425-2e88-405c-8762-a0776cc0ec56 | Fire, Turbulent, Cinematic, Distant, Roaring Aftermath, Swooshes | asteroid falling through the air (ocean-impact demo, 2026-12-14) |
| underwater_blast.mp3 | 834cf9a0-49ce-4e3a-b993-1aa83198788c | Explosions, Designed, Underwater Explosion, Long, Massive, Deep 03 | the hit on the sea, water column (2026-12-14) |
| wave_rumble.mp3 | 86d4c1e3-d4c6-47e3-a884-0b536c020d04 | Water, Wave, Designed, Enhanced Sub Bass, 15 Meter From Waves, Strong | tsunami rolling in (2026-12-14) |
