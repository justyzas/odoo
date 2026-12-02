# -*- coding: utf-8 -*-
{
    "name": "GanntLT 3.5",
    "summary": "GanntLT 3.5 - Interaktyvus projektų ir užduočių Gantt tvarkaraštis (Timeline)",
    "description": """
GanntLT 3.5 - Pažangus Gantt tvarkaraštis projektams ir užduotims
================================================================

Idėjos autorius ir savininkas:
-----------------------------
Benas Jasiulis

100% Standalone (Zero External Dependencies):
--------------------------------------------
* Veikia visiškai autonomiškai be jokių išorinių ar trečiųjų šalių modulių (nereikia project_timeline ar web_timeline).
* Automatiškai sukuria planuojamų datų laukus (planned_date_start, planned_date_end) su integruotu daterange pasirinkimu.
* Integruoja modernų DHTMLX Gantt (Timeline) vaizdą tiesiogiai į Odoo projektų ir užduočių peržiūros perjungiklį (View Switcher - 3 horizontalių juostelių „Timeline“ piktograma).

Pagrindinės funkcijos (v3.5):
----------------------------
* Griežtas 4 lygių prieigos valdymas per „GanntLT“ teisių meniu (No / Can View / Can Track Time / Can Edit) — be jokių „Project Administrator“ apėjimų; esant „No“, Timeline perjungiklis paslepiamas.
* Pilnas suderinamumas su serveriais, kuriuose įdiegti OCA web_timeline / project_timeline (priority=1 + js_class=gannt_lt_timeline).
* Vienintelis prieigos taškas per Odoo viršutinį dešinįjį rodinio perjungiklį („Timeline“ mygtukas šalia Kanban, List, Calendar, Activity) — be jokių papildomų Odoo meniu punktų ar projekto formos mygtukų.
* 3 lygių prieigos teisių modelis:
  - GanntLT: Can View (100% tik peržiūrai skirta Gantt laiko juosta, darbo laikmatis paslėptas).
  - GanntLT: Can Track Time (100% tik peržiūrai skirta Gantt laiko juosta, leidžiamas darbo laikmatis užduoties formoje).
  - GanntLT: Can Edit (pilnas interaktyvus Gantt redagavimas ir darbo laikmačio valdymas).
* Projektuose su tiekimo dokumentais – 4 sekcijos: Projekto užduotys, Pirkimai (PO), Gamyba (MO) ir Pristatymas (DO) + „Visi gamybos užsakymai (MO)“ filtras.
* Interaktyvus vilkimas (Drag-and-Drop) ir trukmės keitimas kairiąja/dešiniąja rankenėle realiuoju laiku (tik Can Edit teisei).
* Pilnas veiksmų atšaukimas (Undo / Atšaukti mygtukas ir Ctrl+Z trumpinys iki 50 veiksmų).
* Daugiapakopis hierarchinis vaizdas: Projektai -> Gairės (Milestones) -> Užduotys -> Po-užduotys -> Po-po-užduotys.
* Kaskadinis perkėlimas: perkeliant projektą ar tėvinę užduotį, visi vidiniai elementai sinchroniškai pasislenka kartu.
* Konteinerio ribų apsauga: tėvinė užduotis ar projektas niekada negali būti trumpesnis nei vidinės užduotys.
* Išmanus pritraukimas (Magnetic Snapping) prie tinklelio ir gretimų užduočių pradžios/pabaigos taškų.
* Tolygus logaritminis mastelis nuo ~2 metų iki ~2 valandų (1 min. tikslumas) su 3 eilučių slenkančia antrašte ir greituoju „Dienos“ mygtuku.
* Pažymėti savaitgaliai ir Lietuvos valstybinės šventės.
* Darbo valandų (8:00 - 17:00, pietūs 12:45-13:45) vizualinis išskyrimas bei rodymo popover langas.
* Planuojamos datos = darbo laikotarpis; Terminas = faktinė pabaiga, automatiškai pažymima paspaudus „Atlikta“ (užduotys), „Complete“ (projektai) ir „Pasiekta“ (gairės); laukas pilkas, taisyti gali tik „Can Edit“.
* Vėlavimo (+, raudona) ir ankstyvo atlikimo (-, žalia) uodegėlės pagal „Atlikta“ žymą; nebaigti pavėlavę darbai – blyški dryžuota uodegėlė iki šiandien ir 🔥.
* Darbo laikmatis: viena vykdoma užduotis darbuotojui (pradedant kitą – privaloma pristabdymo priežastis), įskaitomos tik darbo valandos, po vieną žiniaraščio eilutę dienai.
* Išspręstas hierarchinis konfliktas: vėlavimas griežtai dominuoja tėvinį konteinerį, anuliuodamas ankstyvumą, jei bent viena sub-užduotis viršija planą.
* Minučių apvalinimas į viršų (Ceil Rounding, min. 1 min., 15s -> 1 min.) ir aiškios užvedimo kortelės be trupmeninių 0.1h.
* Gimtoji Odoo MRP sąsaja: Pradėti (btn-primary), Pristabdyti (btn-secondary) su Odoo pauzės vedliu ir Baigti (btn-success).
* Tiesioginis realaus laiko chronometras (Laikmatis) su darbo žiniaraščių (Timesheets) automatine integracija.
* Užduočių priklausomybių ryšiai (Finish-to-Start) su rodyklėmis ir spynos 🔒 apsauga blokuotiems darbams.
* Pilna formos navigacija dvigubu paspaudimu ir Odoo ConfirmationDialog trynimo patvirtinimui.
* Greitas tiesioginis projekto tvarkaraščio eksportas į profesionalų Excel (.xlsx) su hierarchiniu medžiu ir Gantt juostomis.
""",
    "version": "3.5.0",
    "category": "Project Management",
    "author": "Benas Jasiulis",
    "maintainer": "Benas Jasiulis",
    "license": "LGPL-3",
    "depends": ["project", "hr_timesheet"],
    "data": [
        "security/gannt_lt_security.xml",
        "security/ir.model.access.csv",
        "views/project_task_pause_wizard_views.xml",
        "views/project_task_views.xml",
        "views/project_project_views.xml",
        "views/project_milestone_views.xml",
        "views/timeline_menus.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "GanntLT/static/src/components/task_timer_widget/task_timer_widget.js",
            "GanntLT/static/src/components/task_timer_widget/task_timer_widget.xml",
            "GanntLT/static/src/components/task_timer_widget/task_timer_widget.scss",
            "GanntLT/static/src/views/timeline_loader.js",
        ],
        "web.assets_backend_lazy": [
            "GanntLT/static/src/vendor/dhtmlx_gantt/dhtmlxgantt.css",
            "GanntLT/static/src/scss/gannt_lt.scss",
            "GanntLT/static/src/vendor/dhtmlx_gantt/dhtmlxgantt.js",
            "GanntLT/static/src/views/timeline_client_action.js",
            "GanntLT/static/src/views/timeline_client_action.xml",
        ],
    },
    "application": True,
    "installable": True,
    "uninstall_hook": "uninstall_hook",
}
