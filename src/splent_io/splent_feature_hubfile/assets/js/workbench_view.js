// The file workbench of the dataset page (templates/hooks/workbench.html),
// as a repository shows its files: the tree of the files and its filter (or
// the list a narrow screen picks from), the open file's header, and its
// views as tabs, its code in CodeMirror first.
//
// What it knows of the files is the page's data (#workbench-data,
// hooks.workbench_state), read as the bundle loads into window.WORKBENCH,
// with window.workbenchCurrentFileId() naming the open file, for the views
// and the buttons the features that know a kind of file add (uvl,
// factlabel). The workbench opens its first file once the page is parsed,
// when their CodeMirror modes are there.
//
// Opening a file keeps the address of its page: a click adds it to the
// history, so the browser's Back goes to the file before, and moving
// through the tree with the arrow keys replaces it, so Back does not walk
// every file passed on the way.
//
// It sends workbench:loading and workbench:content as a file opens, and
// workbench:view-shown when a view's tab opens, for the views to follow.

const DATA = document.getElementById('workbench-data');
const WORKBENCH = DATA ? parseState(DATA.textContent) : null;

let currentFileId = WORKBENCH ? WORKBENCH.initialFileId : null;
let editor = null;
let requestSeq = 0;
let arrowTimer = 0;

if (WORKBENCH) {
    window.WORKBENCH = WORKBENCH;
    // The name the views of factlabel 0.6 and uvl 0.2 read the files by.
    WORKBENCH.models = WORKBENCH.files;
    window.workbenchCurrentFileId = () => currentFileId;
}

function parseState(text) {
    try {
        return JSON.parse(text);
    } catch (error) {
        console.error('workbench: unreadable data', error);
        return null;
    }
}

const words = () => (WORKBENCH && WORKBENCH.words) || {};
const findFile = id => (WORKBENCH ? WORKBENCH.files.find(f => f.id === id) : null);
const root = () => document.querySelector('[data-workbench]');
const tree = () => document.querySelector('[data-workbench-tree]');

export function initWorkbench() {
    if (!WORKBENCH || !root()) return;
    initEditor();
    initTree();
    initFilter();
    initPicker();
    initTabs();
    initCopy();
    initTooltips();
    const file = findFile(currentFileId);
    if (file) {
        applyFileUi(file);
        load(file.id);
        // The page the reader came to, so Back returns to its file.
        history.replaceState({ ...(history.state || {}), workbenchFileId: file.id }, '');
    }
    window.addEventListener('popstate', onPopState);
}

// ---------- Editor ----------
// Above 1 MB a file is shown as plain text: highlighting it would hold the
// page for seconds.
const PLAIN_THRESHOLD_BYTES = 1024 * 1024;

// The CodeMirror mode of a file, from how its feature shows it (view.mode),
// when CodeMirror knows that mode; plain text otherwise.
function modeOf(file) {
    const mode = file && file.view ? file.view.mode : null;
    return mode && window.CodeMirror && window.CodeMirror.modes[mode] ? mode : null;
}

function initEditor() {
    const textarea = document.getElementById('workbench-editor');
    if (!textarea || !window.CodeMirror) return;
    textarea.classList.remove('d-none');
    editor = window.CodeMirror.fromTextArea(textarea, {
        mode: modeOf(findFile(currentFileId)),
        lineNumbers: true,
        readOnly: true,
        tabSize: 2,
        indentUnit: 2,
        lineWrapping: false,
        foldGutter: true,
        gutters: ['CodeMirror-linenumbers', 'CodeMirror-foldgutter'],
        // The code is read, never written: Tab and Shift-Tab leave it, as
        // they leave any other part of the page, so it traps no keyboard.
        extraKeys: { Tab: false, 'Shift-Tab': false },
    });
    // The name of the code, on the field CodeMirror reads the keys from.
    const label = textarea.getAttribute('aria-label');
    if (label) editor.getInputField().setAttribute('aria-label', label);
    if (currentFileId) setLoading(true);
}

function applyContent(text, file) {
    if (!editor) {
        setLoading(false);
        return;
    }
    const big = (text || '').length > PLAIN_THRESHOLD_BYTES;
    editor.setOption('mode', big ? null : modeOf(file));
    // Deferred, so the skeleton is drawn first: setValue can hold the page
    // for a while on a large file.
    setTimeout(() => {
        try {
            editor.setValue(text || '');
            editor.refresh();
        } finally {
            setLoading(false);
        }
    }, 0);
}

function setLoading(loading) {
    const skeleton = document.getElementById('workbench-skeleton');
    if (skeleton) skeleton.classList.toggle('d-none', !loading);
    const view = document.getElementById('workbench-view-code');
    if (view) view.setAttribute('aria-busy', loading ? 'true' : 'false');
    const cm = document.querySelector('.workbench-view-code .CodeMirror');
    if (cm) cm.classList.toggle('is-loading', loading);
}

// ---------- Opening a file ----------
function selectFile(id, mode = 'push') {
    const file = findFile(id);
    if (!file || id === currentFileId) return;
    currentFileId = id;
    applyFileUi(file);
    load(id);
    if (mode === 'push') {
        history.pushState({ workbenchFileId: id }, '', file.viewUrl);
    } else if (mode === 'replace') {
        history.replaceState({ workbenchFileId: id }, '', file.viewUrl);
    }
}

function onPopState(event) {
    const id = event.state && event.state.workbenchFileId;
    const file = (id && findFile(id)) || fileAtAddress() || findFile(WORKBENCH.initialFileId);
    if (file && file.id !== currentFileId) selectFile(file.id, 'none');
}

// The file whose page the address is, if any.
function fileAtAddress() {
    const here = decodeURIComponent(window.location.pathname);
    return WORKBENCH.files.find(f => {
        try {
            return decodeURIComponent(new URL(f.viewUrl, window.location.href).pathname) === here;
        } catch (_) {
            return false;
        }
    }) || null;
}

// The notice of a copy repaired after it was published, or none.
function showRepaired(text) {
    const note = document.querySelector('[data-workbench-repaired]');
    if (!note) return;
    note.textContent = text || '';
    note.hidden = !text;
}

function load(fileId) {
    const seq = ++requestSeq;
    const file = findFile(fileId);
    setLoading(true);
    // The views show their own loading state.
    document.dispatchEvent(new CustomEvent('workbench:loading', { detail: { fileId } }));
    fetch(file.contentUrl, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
        .then(r => (r.ok ? r.json() : Promise.reject(r.status)))
        .then(data => {
            // A file opened after this one wins.
            if (seq !== requestSeq) return;
            applyContent(data.content || '', file);
            showRepaired(data.repaired_notice);
            // Links the features put in the workbench follow the file, and a
            // file without the field they read has none.
            document.querySelectorAll('[data-workbench-href]').forEach(a => {
                const target = data[a.dataset.workbenchHref];
                if (target) a.href = target;
                a.classList.toggle('d-none', !target);
            });
            document.dispatchEvent(new CustomEvent('workbench:content', { detail: { fileId, data } }));
        })
        .catch(error => {
            if (seq !== requestSeq) return;
            console.error('workbench: the file could not be loaded', error);
            applyContent(words().failed || '', null);
            showRepaired(null);
            document.dispatchEvent(new CustomEvent('workbench:content', { detail: { fileId, data: null, error } }));
        });
}

function applyFileUi(file) {
    const name = document.getElementById('workbench-file-name');
    if (name) name.textContent = file.name;
    const size = document.getElementById('workbench-file-size');
    if (size) size.textContent = file.sizeHuman;
    document.querySelectorAll('[data-workbench-current-name]').forEach(el => {
        el.textContent = file.name;
    });
    document.title = `${file.name} · ${WORKBENCH.datasetTitle}`;
    applyView(file);
    markInTree(file.id);
    const select = document.querySelector('[data-workbench-select]');
    if (select) select.value = String(file.id);
}

// The logo and the name of the open file's format, and the downloads and
// the buttons bound to a format (data-workbench-format), each shown only on
// a file that has it among its export URLs (hubfile.workbench.file_urls).
function applyView(file) {
    const view = file.view || {};
    const logo = document.getElementById('workbench-file-logo');
    const label = document.getElementById('workbench-file-label');
    if (logo) {
        if (view.logo) logo.src = view.logo;
        logo.alt = view.label || '';
        logo.classList.toggle('d-none', !view.logo);
    }
    if (label) {
        label.textContent = view.label || '';
        label.classList.toggle('d-none', Boolean(view.logo));
    }
    const fileExport = document.getElementById('workbench-export-file');
    if (fileExport && view.label) fileExport.textContent = view.label;
    const urls = file.exportUrls || {};
    document.querySelectorAll('#workbench-export-menu [data-export]').forEach(a => {
        const url = urls[a.dataset.export];
        if (url) a.href = url;
        (a.closest('li') || a).classList.toggle('d-none', !url);
    });
    document.querySelectorAll('[data-workbench-format]').forEach(el => {
        el.classList.toggle('d-none', !urls[el.dataset.workbenchFormat]);
    });
}

// ---------- The tree ----------
// One of its entries takes the Tab key, the open file's, and the arrow keys
// move between them.
const treeItems = () => [...tree().querySelectorAll('.workbench-tree-item')];
const shownItems = () => treeItems().filter(el => el.getClientRects().length > 0);
const linkOf = id => tree().querySelector(`.workbench-tree-link[data-file-id="${id}"]`);

function initTree() {
    const el = tree();
    if (!el) return;
    el.addEventListener('click', event => {
        const link = event.target.closest('.workbench-tree-link');
        if (link) {
            // A new tab or window opens the file's page as it is.
            if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            clearTimeout(arrowTimer);
            setRoving(link);
            selectFile(Number(link.dataset.fileId), 'push');
            return;
        }
        const folder = event.target.closest('.workbench-tree-toggle');
        if (folder) setFolderOpen(folder, folder.getAttribute('aria-expanded') !== 'true');
    });
    el.addEventListener('keydown', onTreeKey);
    setRoving(linkOf(currentFileId) || treeItems()[0]);
}

function onTreeKey(event) {
    const item = event.target.closest('.workbench-tree-item');
    if (!item) return;
    const items = shownItems();
    const index = items.indexOf(item);
    const isFolder = item.classList.contains('workbench-tree-toggle');
    const open = isFolder && item.getAttribute('aria-expanded') === 'true';
    let next = null;
    switch (event.key) {
        case 'ArrowDown':
            next = items[index + 1];
            break;
        case 'ArrowUp':
            if (index === 0) {
                const filter = document.querySelector('[data-workbench-filter]');
                if (filter && filter.getClientRects().length) {
                    event.preventDefault();
                    filter.focus();
                    return;
                }
            }
            next = items[index - 1];
            break;
        case 'Home':
            next = items[0];
            break;
        case 'End':
            next = items[items.length - 1];
            break;
        case 'ArrowRight':
            if (isFolder && !open) setFolderOpen(item, true);
            else if (isFolder) next = items[index + 1];
            else return;
            break;
        case 'ArrowLeft':
            if (isFolder && open) setFolderOpen(item, false);
            else next = parentFolderOf(item);
            break;
        default:
            return;
    }
    event.preventDefault();
    if (next) focusItem(next, true);
}

function focusItem(item, open) {
    setRoving(item);
    item.focus();
    if (open && item.classList.contains('workbench-tree-link')) {
        // Opened once the keys rest, so passing a file does not load it.
        clearTimeout(arrowTimer);
        const id = Number(item.dataset.fileId);
        arrowTimer = setTimeout(() => selectFile(id, 'replace'), 180);
    }
}

function setRoving(item) {
    if (!item) return;
    treeItems().forEach(el => { el.tabIndex = el === item ? 0 : -1; });
}

function parentFolderOf(item) {
    const list = item.closest('li').parentElement;
    const folder = list && list.closest('.workbench-tree-folder');
    return folder ? folder.querySelector(':scope > .workbench-tree-toggle') : null;
}

function setFolderOpen(button, open) {
    button.setAttribute('aria-expanded', open ? 'true' : 'false');
    button.closest('.workbench-tree-folder').classList.toggle('is-collapsed', !open);
}

function markInTree(id) {
    const el = tree();
    if (!el) return;
    el.querySelectorAll('.workbench-tree-link[aria-current]').forEach(a => a.removeAttribute('aria-current'));
    const link = linkOf(id);
    if (!link) return;
    link.setAttribute('aria-current', 'page');
    // Its folders open, and the tree scrolled to it, the page left where it is.
    for (let folder = link.closest('.workbench-tree-folder'); folder; folder = folder.parentElement.closest('.workbench-tree-folder')) {
        setFolderOpen(folder.querySelector(':scope > .workbench-tree-toggle'), true);
    }
    if (!el.contains(document.activeElement)) setRoving(link);
    const box = el.getBoundingClientRect();
    const row = link.getBoundingClientRect();
    if (row.top < box.top) el.scrollTop -= box.top - row.top;
    else if (row.bottom > box.bottom) el.scrollTop += row.bottom - box.bottom;
}

// ---------- The filter ----------
function initFilter() {
    const filter = document.querySelector('[data-workbench-filter]');
    if (!filter || !tree()) return;
    filter.addEventListener('input', () => applyFilter(filter.value));
    filter.addEventListener('keydown', event => {
        const first = shownItems().find(el => el.classList.contains('workbench-tree-link'));
        if (event.key === 'ArrowDown') {
            const item = shownItems()[0];
            if (item) {
                event.preventDefault();
                focusItem(item, false);
            }
        } else if (event.key === 'Enter' && first) {
            event.preventDefault();
            focusItem(first, false);
            selectFile(Number(first.dataset.fileId), 'push');
        } else if (event.key === 'Escape' && filter.value) {
            event.preventDefault();
            filter.value = '';
            applyFilter('');
        }
    });
}

function applyFilter(query) {
    const el = tree();
    const q = query.trim().toLowerCase();
    el.classList.toggle('is-filtering', Boolean(q));
    el.querySelectorAll('.workbench-tree-file').forEach(li => {
        const path = li.querySelector('.workbench-tree-link').dataset.filePath || '';
        li.hidden = Boolean(q) && !path.includes(q);
    });
    el.querySelectorAll('.workbench-tree-folder').forEach(li => {
        li.hidden = Boolean(q) && !li.querySelector('.workbench-tree-file:not([hidden])');
    });
    const anyShown = Boolean(el.querySelector('.workbench-tree-file:not([hidden])'));
    const empty = document.querySelector('[data-workbench-empty]');
    if (empty) empty.hidden = anyShown;
    // The Tab key still reaches the tree: the open file, or the first shown.
    const current = linkOf(currentFileId);
    const reachable = current && current.getClientRects().length ? current : shownItems()[0];
    setRoving(reachable);
}

// ---------- The list of a narrow screen ----------
function initPicker() {
    const select = document.querySelector('[data-workbench-select]');
    if (select) select.addEventListener('change', () => selectFile(Number(select.value), 'push'));
}

// ---------- The views ----------
const viewKey = () => `${WORKBENCH.panelStorage}.view`;

function initTabs() {
    const tablist = document.querySelector('[data-workbench-tabs]');
    if (!tablist || tablist.getAttribute('role') !== 'tablist') return;
    const tabs = [...tablist.querySelectorAll('[role="tab"]')];
    tabs.forEach(tab => tab.addEventListener('click', () => showView(tab.dataset.workbenchView, true)));
    tablist.addEventListener('keydown', event => {
        const index = tabs.indexOf(document.activeElement);
        if (index < 0) return;
        let next;
        if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
        else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
        else if (event.key === 'Home') next = 0;
        else if (event.key === 'End') next = tabs.length - 1;
        else return;
        event.preventDefault();
        tabs[next].focus();
        showView(tabs[next].dataset.workbenchView, true);
    });
    // The view the reader chose last, on every file and every dataset.
    let remembered = null;
    try {
        remembered = localStorage.getItem(viewKey());
    } catch (_) { /* no storage */ }
    if (remembered && remembered !== 'code' && tabs.some(t => t.dataset.workbenchView === remembered)) {
        showView(remembered, false);
    }
}

function showView(key, remember) {
    document.querySelectorAll('[data-workbench-tabs] [role="tab"]').forEach(tab => {
        const on = tab.dataset.workbenchView === key;
        tab.setAttribute('aria-selected', on ? 'true' : 'false');
        tab.tabIndex = on ? 0 : -1;
    });
    document.querySelectorAll('[data-workbench] .workbench-view').forEach(panel => {
        panel.hidden = panel.id !== `workbench-view-${key}`;
    });
    document.querySelectorAll('[data-workbench-view-actions]').forEach(el => {
        el.hidden = el.dataset.workbenchViewActions !== key;
    });
    if (key === 'code' && editor) setTimeout(() => editor.refresh(), 0);
    if (remember) {
        try {
            localStorage.setItem(viewKey(), key);
        } catch (_) { /* no storage */ }
    }
    document.dispatchEvent(new CustomEvent('workbench:view-shown', { detail: { key, fileId: currentFileId } }));
}

// ---------- Copy ----------
function initCopy() {
    const button = document.getElementById('workbench-copy');
    if (!button) return;
    button.addEventListener('click', () => {
        const content = editor ? editor.getValue() : '';
        navigator.clipboard.writeText(content).then(() => flash(button, words().copied));
    });
}

// The tooltip says it for a moment, and a screen reader hears it.
function flash(button, text) {
    if (!text) return;
    const status = document.querySelector('[data-workbench-status]');
    if (status) {
        status.textContent = '';
        setTimeout(() => { status.textContent = text; }, 50);
    }
    const Tooltip = window.bootstrap && window.bootstrap.Tooltip;
    if (!Tooltip) return;
    const original = button.getAttribute('data-bs-original-title') || button.getAttribute('title') || '';
    const tooltip = Tooltip.getOrCreateInstance(button);
    tooltip.setContent({ '.tooltip-inner': text });
    tooltip.show();
    setTimeout(() => {
        tooltip.hide();
        tooltip.setContent({ '.tooltip-inner': original });
    }, 1500);
}

// ---------- Tooltips ----------
// Only the workbench's own and those of the dialogs the features add
// (data-workbench-dialog). The shell starts those of the rest of the page,
// and whichever runs first, the other finds the instance and leaves it.
function initTooltips() {
    const Tooltip = window.bootstrap && window.bootstrap.Tooltip;
    if (!Tooltip) return;
    document.querySelectorAll('[data-workbench], [data-workbench-dialog]').forEach(scope => {
        scope.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(el => Tooltip.getOrCreateInstance(el));
    });
}
