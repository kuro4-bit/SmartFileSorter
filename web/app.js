"use strict";

const byId = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="sorter-token"]').content;
const form = byId("settings-form");
const ruleList = byId("rule-list");
const trashConfirm = byId("empty-trash-confirm");
const labels = { downloads: "Downloads", desktop: "Desktop" };
let plan = null;
let last = null;
let ready = false;
let working = false;
let historyNeedsLoad = false;
let trashNeedsLoad = false;
let trashLoaded = false;
let trashToDelete = null;

async function request(path, payload) {
    const headers = { "X-Sorter-Token": token };
    const options = { headers };
    if (payload !== undefined) {
        headers["Content-Type"] = "application/json";
        options.method = "POST";
        options.body = JSON.stringify(payload);
    }
    const response = await fetch(path, options);
    const body = await response.json();
    if (!response.ok) {
        throw new Error(body.error || "Ứng dụng không xử lý được yêu cầu.");
    }
    return body;
}

function appendIssues(container, messages, total = messages.length) {
    if (!messages.length) return;
    const list = document.createElement("ul");
    for (const message of messages) {
        const item = document.createElement("li");
        item.textContent = message;
        list.append(item);
    }
    if (total > messages.length) {
        const item = document.createElement("li");
        item.textContent = `Còn ${total - messages.length} tệp gặp lỗi.`;
        list.append(item);
    }
    container.append(list);
}

function notice(text, tone = "success", messages = [], total = messages.length) {
    const box = byId("notice");
    box.replaceChildren();
    box.hidden = !text;
    box.dataset.tone = tone;
    if (text) {
        const heading = document.createElement("strong");
        heading.textContent = text;
        box.append(heading);
        appendIssues(box, messages, total);
    }
}

function selectedInstallers() {
    return Array.from(byId("installer-list").querySelectorAll("input:checked"), (input) => Number(input.value));
}

function selectedTrashItems() {
    return Array.from(byId("trash-items").querySelectorAll("input:checked"), (input) => input.value);
}

function refreshControls() {
    const moves = plan?.rows.filter((row) => row.kind === "move").length ?? 0;
    const selected = selectedInstallers().length;
    const busy = working || !ready;
    byId("scan").disabled = busy;
    byId("undo").disabled = busy || !last?.remaining;
    byId("open-trash").disabled = busy;
    byId("empty-trash").disabled = busy;
    byId("trash-refresh").disabled = busy;
    const trashInputs = byId("trash-items").querySelectorAll("input");
    const trashSelected = selectedTrashItems().length;
    byId("delete-trash-files").disabled = busy || trashSelected === 0;
    for (const checkbox of trashInputs) checkbox.disabled = busy;
    if (trashLoaded) {
        byId("trash-count").textContent = `${trashInputs.length} mục · Đã chọn ${trashSelected}`;
    }
    byId("clean").disabled = busy || moves + selected === 0;
    for (const checkbox of byId("installer-list").querySelectorAll("input")) {
        checkbox.disabled = busy;
    }
    byId("save").disabled = busy;
    byId("add-rule").disabled = busy;
    byId("history-refresh").disabled = busy;
    for (const button of byId("history-list").querySelectorAll("[data-undo-batch]")) {
        button.disabled = busy;
    }
    byId("selection").textContent = moves + selected
        ? `${moves + selected} tệp sẽ được dọn${selected ? ` · ${selected} bộ cài` : ""}`
        : "Chưa có tệp được chọn để dọn";
}

async function run(action, currentButton, busyText) {
    if (working) return;
    working = true;
    const original = currentButton ? Array.from(currentButton.childNodes) : [];
    if (currentButton) currentButton.textContent = busyText;
    refreshControls();
    notice("");
    try {
        await action();
    } catch (error) {
        notice(error.message, "error");
    } finally {
        working = false;
        if (currentButton) currentButton.replaceChildren(...original);
        refreshControls();
        if (historyNeedsLoad && ready && !byId("history").hidden) loadHistory();
        if (trashNeedsLoad && ready && !byId("trash").hidden) loadTrash();
    }
}

function batchTime(started) {
    return new Date(started).toLocaleString("vi-VN", { dateStyle: "medium", timeStyle: "medium" });
}

function renderLast(value) {
    last = value;
    byId("last-run").hidden = !value;
    if (!value) return;
    const when = batchTime(value.started);
    const details = [`${value.total} tệp đã dọn`];
    if (value.remaining) details.push(`${value.remaining} tệp có thể hoàn tác`);
    if (value.restored) details.push(`${value.restored} đã hoàn tác`);
    if (value.purged) details.push(`${value.purged} đã xóa vĩnh viễn`);
    byId("last-summary").textContent = [when, ...details].join(" · ");
}

function renderPaths(config) {
    for (const key of Object.keys(labels)) {
        const path = byId(`path-${key}`);
        path.textContent = config.sources[key];
        path.title = config.sources[key];
    }
}

function updateRuleControls() {
    const groups = Array.from(ruleList.children);
    groups.forEach((group, index) => {
        group.querySelector("legend").textContent = `Luật ${index + 1}`;
        group.querySelector('[data-action="up"]').disabled = index === 0;
        group.querySelector('[data-action="down"]').disabled = index === groups.length - 1;
    });
}

function addRule(rule = { name: "", scope: "all", contains: "", extensions: "", destination: "" }) {
    const fieldset = byId("rule-template").content.firstElementChild.cloneNode(true);
    for (const input of fieldset.querySelectorAll("[data-field]")) {
        input.value = rule[input.dataset.field];
    }
    ruleList.append(fieldset);
    return fieldset;
}

function renderSettings(config) {
    for (const key of Object.keys(labels)) {
        form.elements.namedItem(key).value = config.sources[key];
    }
    form.elements.namedItem("installer_days").value = config.installer_days;
    ruleList.replaceChildren();
    config.rules.forEach(addRule);
    updateRuleControls();
}

function readSettings() {
    const sources = Object.fromEntries(Object.keys(labels).map(
        (key) => [key, form.elements.namedItem(key).value],
    ));
    const rules = Array.from(ruleList.children, (group) => Object.fromEntries(
        Array.from(group.querySelectorAll("[data-field]"), (field) => [field.dataset.field, field.value]),
    ));
    return { sources, rules, installer_days: form.elements.namedItem("installer_days").valueAsNumber };
}

function renderMove(tbody, row) {
    const line = tbody.insertRow();
    const file = line.insertCell();
    const name = document.createElement("strong");
    const source = document.createElement("small");
    name.textContent = row.name;
    source.textContent = labels[row.location];
    file.append(name, source);
    file.title = row.source;
    const rule = document.createElement("span");
    rule.className = "tag";
    rule.textContent = row.rule;
    line.insertCell().append(rule);
    const target = line.insertCell();
    target.className = "target";
    target.textContent = row.target;
}

function renderInstaller(list, row) {
    const label = document.createElement("label");
    label.className = "installer-row";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = row.id;
    const filename = document.createElement("strong");
    filename.textContent = row.name;
    const source = document.createElement("small");
    source.textContent = labels[row.location];
    label.append(input, filename, source);
    label.title = row.source;
    list.append(label);
}

function renderPreview(value) {
    plan = value;
    const messages = byId("preview-errors");
    const moves = byId("move-list");
    const installers = byId("installer-list");
    messages.replaceChildren();
    moves.replaceChildren();
    installers.replaceChildren();
    if (value) {
        appendIssues(messages, value.errors, value.error_count);
        for (const row of value.rows) {
            if (row.kind === "move") renderMove(moves, row);
            else renderInstaller(installers, row);
        }
    }
    const moved = moves.childElementCount;
    const offered = installers.childElementCount;
    byId("moves").hidden = moved === 0;
    byId("installers").hidden = offered === 0;
    byId("empty").hidden = moved + offered > 0;
    messages.hidden = !value?.error_count;
    byId("summary").textContent = value
        ? `${moved} tệp khớp luật · ${offered} bộ cài cũ · ${value.skipped} tệp bỏ qua`
        : "Quét hai thư mục để tìm các tệp phù hợp với luật.";
    byId("empty").querySelector("p").textContent = value
        ? "Không tìm thấy tệp cần dọn" : "Chưa có bản xem trước";
    byId("empty").querySelector("small").textContent = value
        ? "Bạn có thể chỉnh luật hoặc quét lại khi có tệp mới."
        : "Các tệp và vị trí đích sẽ xuất hiện tại đây.";
}

function renderHistoryFiles(details, batchId) {
    const status = details.querySelector(".history-file-status");
    const table = details.querySelector(".table-wrap");
    const tbody = table.querySelector("tbody");
    let loading = false;
    const states = {
        done: "Chưa hoàn tác",
        restored: "Đã hoàn tác",
        purged: "Đã xóa vĩnh viễn",
        failed: "Dọn thất bại",
    };
    details.addEventListener("toggle", async () => {
        if (!details.open || loading || tbody.childElementCount) return;
        loading = true;
        status.textContent = "Đang tải danh sách tệp…";
        try {
            const result = await request("/api/history/files", { batch: batchId });
            for (const file of result.files) {
                const row = tbody.insertRow();
                const first = row.insertCell();
                const name = document.createElement("strong");
                const state = document.createElement("small");
                name.textContent = file.name;
                state.textContent = states[file.state] || "Đang xử lý";
                first.append(name, state);
                for (const path of [file.source, file.target]) {
                    const cell = row.insertCell();
                    cell.className = "target";
                    cell.textContent = path;
                }
            }
            status.hidden = true;
            table.hidden = false;
        } catch (error) {
            status.textContent = error.message;
        } finally {
            loading = false;
        }
    });
}

function renderHistory(batches) {
    const list = byId("history-list");
    const expanded = new Set(
        Array.from(list.querySelectorAll("details[open]"), (details) => details.closest("article").dataset.batch),
    );
    list.replaceChildren();
    byId("history-empty").hidden = batches.length > 0;
    byId("history-empty").textContent = "Chưa có đợt dọn nào.";
    for (const batch of batches) {
        const card = byId("history-template").content.firstElementChild.cloneNode(true);
        card.dataset.batch = batch.id;
        const time = card.querySelector("time");
        time.dateTime = batch.started;
        time.textContent = batchTime(batch.started);
        const counts = [`${batch.total} tệp`];
        if (batch.remaining) counts.push(`${batch.remaining} chưa hoàn tác`);
        if (batch.restored) counts.push(`${batch.restored} đã hoàn tác`);
        if (batch.purged) counts.push(`${batch.purged} đã xóa vĩnh viễn`);
        if (batch.failed) counts.push(`${batch.failed} dọn thất bại`);
        card.querySelector(".history-counts").textContent = counts.join(" · ");
        const button = card.querySelector("[data-undo-batch]");
        button.hidden = !batch.remaining;
        button.setAttribute("aria-label", `Hoàn tác đợt ${time.textContent}`);
        button.addEventListener("click", () => run(() => undoBatch(batch.id, true), button, "Đang hoàn tác…"));
        const details = card.querySelector("details");
        details.querySelector("summary").textContent = `Xem ${batch.total} tệp`;
        renderHistoryFiles(details, batch.id);
        list.append(card);
        details.open = expanded.has(String(batch.id));
    }
}

function loadHistory() {
    historyNeedsLoad = false;
    return run(async () => {
        try {
            const result = await request("/api/history");
            renderHistory(result.batches);
            renderLast(result.last);
        } catch (error) {
            byId("history-empty").textContent = "Không tải được lịch sử. Bấm Làm mới để thử lại.";
            throw error;
        }
    }, byId("history-refresh"), "Đang tải…");
}

async function undoBatch(batch, fromHistory = false) {
    const path = fromHistory ? "/api/history/undo" : "/api/undo";
    const result = await request(path, { batch });
    renderPreview(null);
    renderLast(result.last);
    if (fromHistory) {
        renderHistory(result.batches);
        historyNeedsLoad = false;
        byId("history-list").querySelector(`[data-batch="${batch}"] h2`)?.focus();
    }
    notice(`Đã trả ${result.restored} tệp về vị trí cũ.`,
        result.error_count ? "warning" : "success", result.errors, result.error_count);
    if (fromHistory && result.error_count) byId("notice").scrollIntoView({ block: "nearest" });
}

function renderTrash(result) {
    const body = byId("trash-items");
    const selected = new Set(selectedTrashItems());
    body.replaceChildren();
    for (const item of result.items) {
        const row = body.insertRow();
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.id = `trash-item-${item.id}`;
        checkbox.value = item.id;
        checkbox.checked = selected.has(item.id);
        row.insertCell().append(checkbox);

        const label = document.createElement("label");
        label.htmlFor = checkbox.id;
        const name = document.createElement("strong");
        name.textContent = item.name;
        const location = document.createElement("small");
        location.textContent = item.started ? `Đợt ${batchTime(item.started)}` : item.location;
        label.append(name, location);
        row.insertCell().append(label);

        const original = row.insertCell();
        original.className = "target";
        original.textContent = item.source || "—";
    }
    const errors = byId("trash-errors");
    errors.replaceChildren();
    appendIssues(errors, result.errors, result.error_count);
    errors.hidden = !result.error_count;
    byId("trash-files").hidden = result.items.length === 0;
    byId("trash-empty").hidden = result.items.length > 0;
    byId("trash-empty").textContent = result.error_count ? "Chưa đọc được mục nào." : "Thùng rác đang trống.";
    trashLoaded = true;
}

function loadTrash() {
    trashNeedsLoad = false;
    return run(async () => {
        try {
            renderTrash(await request("/api/trash"));
        } catch (error) {
            if (!trashLoaded) byId("trash-count").textContent = "Không tải được danh sách. Bấm Làm mới để thử lại.";
            throw error;
        }
    }, byId("trash-refresh"), "Đang tải…");
}

function confirmTrashDeletion(items = null) {
    trashToDelete = items;
    byId("empty-trash-title").textContent = items ? "Xóa mục đã chọn?" : "Dọn sạch thùng rác?";
    byId("empty-trash-description").textContent = items
        ? `Thao tác này xóa vĩnh viễn ${items.length} mục đã chọn khỏi thùng rác của Smart File Sorter.`
        : "Thao tác này xóa vĩnh viễn toàn bộ nội dung trong thùng rác của Smart File Sorter.";
    trashConfirm.returnValue = "";
    trashConfirm.showModal();
}

function renderView() {
    const selected = location.hash.slice(1);
    const sections = ["dashboard", "history", "trash", "settings"];
    const view = sections.includes(selected) ? selected : "dashboard";
    for (const section of sections) byId(section).hidden = section !== view;
    for (const link of document.querySelectorAll("[data-view]")) {
        if (link.dataset.view === view) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
    }
    if (view === "history") {
        historyNeedsLoad = true;
        if (ready && !working) loadHistory();
    }
    if (view === "trash") {
        trashNeedsLoad = true;
        if (ready && !working) loadTrash();
    }
}

window.addEventListener("hashchange", renderView);
byId("history-refresh").addEventListener("click", loadHistory);
byId("trash-refresh").addEventListener("click", loadTrash);
byId("trash-items").addEventListener("change", refreshControls);
byId("installer-list").addEventListener("change", refreshControls);
byId("add-rule").addEventListener("click", () => {
    addRule().querySelector("input").focus();
    updateRuleControls();
});
ruleList.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const fieldset = button.closest("fieldset");
    if (button.dataset.action === "remove") {
        fieldset.remove();
        byId("add-rule").focus();
    } else if (button.dataset.action === "up" && fieldset.previousElementSibling) {
        fieldset.previousElementSibling.before(fieldset);
        fieldset.querySelector("input").focus();
    } else if (button.dataset.action === "down" && fieldset.nextElementSibling) {
        fieldset.nextElementSibling.after(fieldset);
        fieldset.querySelector("input").focus();
    }
    updateRuleControls();
});
form.addEventListener("submit", (event) => {
    event.preventDefault();
    run(async () => {
        const result = await request("/api/settings", readSettings());
        renderPaths(result.config);
        renderSettings(result.config);
        renderPreview(null);
        notice("Đã lưu cài đặt. Quét lại thư mục để áp dụng luật mới.");
    }, byId("save"), "Đang lưu…");
});
byId("scan").addEventListener("click", () => run(async () => {
    renderPreview(null);
    renderPreview(await request("/api/preview", {}));
}, byId("scan"), "Đang quét…"));
byId("clean").addEventListener("click", () => run(async () => {
    const payload = { token: plan.token, installers: selectedInstallers() };
    renderPreview(null);
    const result = await request("/api/clean", payload);
    renderLast(result.last);
    const message = `Đã phân loại ${result.moved} tệp và chuyển ${result.recycled} bộ cài vào thùng rác của ứng dụng.`;
    notice(message, result.error_count ? "warning" : "success", result.errors, result.error_count);
}, byId("clean"), "Đang dọn…"));
byId("undo").addEventListener("click", () => run(() => undoBatch(last.id), byId("undo"), "Đang hoàn tác…"));
byId("open-trash").addEventListener("click", () => run(async () => {
    await request("/api/trash/open", {});
    notice("Đã mở thùng rác của ứng dụng.");
}, byId("open-trash"), "Đang mở…"));
byId("empty-trash").addEventListener("click", () => confirmTrashDeletion());
byId("delete-trash-files").addEventListener("click", () => {
    const items = selectedTrashItems();
    if (items.length) confirmTrashDeletion(items);
});
trashConfirm.addEventListener("close", () => {
    const items = trashToDelete;
    trashToDelete = null;
    if (trashConfirm.returnValue !== "empty") return;
    run(async () => {
        const path = items ? "/api/trash/delete" : "/api/trash/empty";
        const result = await request(path, { confirmed: true, items });
        renderLast(result.last);
        if (result.trash) {
            trashNeedsLoad = false;
            renderTrash(result.trash);
        }
        const message = result.deleted || result.error_count
            ? `Đã xóa vĩnh viễn ${result.deleted} mục khỏi thùng rác.`
            : "Thùng rác đang trống.";
        notice(message, result.error_count ? "warning" : "success", result.errors, result.error_count);
    }, byId(items ? "delete-trash-files" : "empty-trash"), "Đang xóa…");
});

renderView();
run(async () => {
    const result = await request("/api/state");
    renderPaths(result.config);
    renderSettings(result.config);
    renderLast(result.last);
    if (result.recovery.length) {
        notice("Một số thao tác cần kiểm tra.", "warning", result.recovery);
    }
    ready = true;
});
