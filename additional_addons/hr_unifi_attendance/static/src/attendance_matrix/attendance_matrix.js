import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { formatDate, serializeDate } from "@web/core/l10n/dates";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const { DateTime } = luxon;

const STATUS_INFO = {
    present: { label: "P", title: _t("Present"), cls: "o_unifi_present" },
    absent: { label: "A", title: _t("Absent"), cls: "o_unifi_absent" },
    excused: { label: "E", title: _t("Excused"), cls: "o_unifi_excused" },
    holiday: { label: "H", title: _t("Public holiday / leave"), cls: "o_unifi_holiday" },
    non_working: { label: "·", title: _t("Non-working day"), cls: "o_unifi_non_working" },
    pending: { label: "…", title: _t("Pending (before check time)"), cls: "o_unifi_pending" },
};

export class AttendanceMatrix extends Component {
    static template = "hr_unifi_attendance.AttendanceMatrix";
    static components = { Layout };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.statusInfo = STATUS_INFO;
        this.state = useState({
            weekStart: DateTime.local().startOf("week"),
            departmentId: false,
            search: "",
            loading: true,
            recomputing: false,
            data: { dates: [], departments: [], rows: [], can_manage: false },
        });
        onWillStart(() => this.load());
    }

    get weekEnd() {
        return this.state.weekStart.plus({ days: 6 });
    }

    get title() {
        return `${formatDate(this.state.weekStart)} – ${formatDate(this.weekEnd)}`;
    }

    get today() {
        return serializeDate(DateTime.local());
    }

    get rows() {
        const term = this.state.search.trim().toLowerCase();
        if (!term) {
            return this.state.data.rows;
        }
        return this.state.data.rows.filter(
            (row) =>
                row.name.toLowerCase().includes(term) || row.department.toLowerCase().includes(term)
        );
    }

    get columns() {
        return this.state.data.dates.map((iso) => {
            const date = DateTime.fromISO(iso);
            return {
                iso,
                weekday: date.toFormat("ccc"),
                day: date.toFormat("dd.LL"),
                isWeekend: date.weekday > 5,
                isToday: iso === this.today,
            };
        });
    }

    get dayTotals() {
        const totals = {};
        for (const iso of this.state.data.dates) {
            totals[iso] = { present: 0, absent: 0 };
        }
        for (const row of this.rows) {
            for (const [iso, cell] of Object.entries(row.cells)) {
                if (cell.status in totals[iso]) {
                    totals[iso][cell.status]++;
                }
            }
        }
        return totals;
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.orm.call("attendance.day", "get_matrix", [
            serializeDate(this.state.weekStart),
            serializeDate(this.weekEnd),
            this.state.departmentId || false,
        ]);
        this.state.loading = false;
    }

    async shiftWeek(weeks) {
        this.state.weekStart = weeks
            ? this.state.weekStart.plus({ weeks })
            : DateTime.local().startOf("week");
        await this.load();
    }

    async onDepartmentChange(ev) {
        this.state.departmentId = parseInt(ev.target.value) || false;
        await this.load();
    }

    onSearchInput(ev) {
        this.state.search = ev.target.value;
    }

    async recompute() {
        this.state.recomputing = true;
        try {
            await this.orm.call("attendance.day", "action_recompute_range", [
                serializeDate(this.state.weekStart),
                serializeDate(this.weekEnd),
            ]);
        } finally {
            this.state.recomputing = false;
        }
        await this.load();
    }

    cellTitle(row, iso) {
        const cell = row.cells[iso];
        if (!cell) {
            return _t("No record");
        }
        if (!cell.status) {
            return cell.shift_name || "";
        }
        const parts = [STATUS_INFO[cell.status].title];
        if (cell.shift_name) {
            parts.push(cell.shift_name);
        }
        if (cell.first) {
            parts.push(`${cell.first} – ${cell.last} (${cell.count})`);
        }
        if (cell.exception) {
            parts.push(cell.exception);
        }
        return parts.join("\n");
    }

    async onCellClick(row, iso) {
        const cell = row.cells[iso];
        if (!cell || !cell.id) {
            return;
        }
        let method = false;
        if (cell.status === "absent") {
            method = "action_create_exception";
        } else if (cell.count && this.state.data.can_manage) {
            method = "action_view_events";
        }
        if (!method) {
            return;
        }
        const action = await this.orm.call("attendance.day", method, [[cell.id]]);
        await this.action.doAction(action, { onClose: () => this.load() });
    }

    openEmployee(row) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hr.employee",
            res_id: row.employee_id,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("hr_unifi_attendance.attendance_matrix", AttendanceMatrix);
