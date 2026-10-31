import Dropzone from "dropzone";

import { initializeGithubUpload } from "./github_upload.js";

// The upload zone of dataset's upload form (templates/hooks/upload_zone.html):
// a Dropzone that stages each file in the zone's upload (data-upload-id) as
// soon as it is dropped, and the provider of dataset's upload contract, which
// tells the form's steps what the zone holds and which files the form sends
// (manifest()). dataset defines the contract (window.SPLENT.dataset.uploads,
// assets/js/upload_contract.js there) and this feature implements it, so
// hubfile requires dataset and never the reverse.
//
// The server checks every file and refuses what the hub does not take, with
// the reason, which the file shows. The zone checks the same limits first
// (data-limits, the server's own), so a file that is too big is not sent.
// A file type may add a check of its own here, in the browser: the features
// that know it register it in window.SPLENT.hubfile.fileChecks, by the
// type's name, as a function of the file's text that throws what is wrong
// (uvl checks the syntax of a UVL model).

// No element is made a dropzone by its class: this script makes the one zone.
Dropzone.autoDiscover = false;

const FILES_PER_PAGE = 5;
// More loose files than this go in a ZIP.
const MAX_LOOSE_FILES = 20;

// Dropzone's states, as the text the contract names.
const CONTRACT_STATUS = {
    [Dropzone.ADDED]: "queued",
    [Dropzone.QUEUED]: "queued",
    [Dropzone.UPLOADING]: "uploading",
    [Dropzone.SUCCESS]: "success",
    [Dropzone.ERROR]: "error",
    [Dropzone.CANCELED]: "canceled",
};

// A feather icon as markup, for the HTML this script builds: the shell's
// feather.replace() has already run over the page by then.
function icon(name, size = 16) {
    const feather = window.feather;
    if (!feather || !feather.icons[name]) return "";
    return feather.icons[name].toSvg({ width: size, height: size, "aria-hidden": "true", focusable: "false" });
}

// The browser checks of the file types, which features load after this bundle:
// asked for when a file comes, so the order the scripts load in does not
// matter.
function fileCheck(typeName) {
    const hubfile = window.SPLENT && window.SPLENT.hubfile;
    const checks = (hubfile && hubfile.fileChecks) || {};
    return typeof checks[typeName] === "function" ? checks[typeName] : null;
}

// crypto.randomUUID() only exists on HTTPS and localhost.
function newUuid() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") return window.crypto.randomUUID();
    const bytes = window.crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function previewTemplate() {
    return `
<li class="list-group-item d-flex align-items-start hubfile-upload-item">
    <span class="text-muted pt-1">${icon("file-text")}</span>
    <div class="flex-grow-1 hubfile-upload-name">
        <div class="d-flex flex-wrap align-items-center gap-2">
            <span class="fw-semibold" data-dz-name></span>
            <span class="small text-muted" data-dz-size></span>
            <span class="d-inline-flex flex-wrap gap-1" data-hubfile-badges></span>
        </div>
        <div class="progress hubfile-upload-progress mt-2">
            <div class="progress-bar" role="progressbar" data-dz-uploadprogress></div>
        </div>
        <div class="small text-danger mt-1" data-dz-errormessage></div>
        <div data-hubfile-syntax></div>
    </div>
    <button type="button" class="btn btn-sm btn-light" data-dz-remove title="Remove file" aria-label="Remove file">${icon("x")}</button>
</li>`;
}

function badge(file, text, tone) {
    const holder = file.previewElement && file.previewElement.querySelector("[data-hubfile-badges]");
    if (!holder) return;
    const element = document.createElement("span");
    element.className = `badge text-bg-${tone}`;
    element.textContent = text;
    holder.append(element);
}

// What the server answered, or Dropzone's own reason, as a sentence.
function errorText(message) {
    if (typeof message === "string") return message;
    if (message && (message.message || message.error)) return message.message || message.error;
    return "Upload failed";
}

// 10 MB, 512 KB or 100 bytes, as the server writes a size.
function sizeText(bytes) {
    const units = [["GB", 1024 ** 3], ["MB", 1024 ** 2], ["KB", 1024]];
    for (const [unit, factor] of units) {
        if (bytes >= factor) return `${(bytes / factor).toFixed(1).replace(/\.0$/, "")} ${unit}`;
    }
    return `${bytes} bytes`;
}

// What the zone takes, from the limits the page carries: the type of a file
// by its name, and whether it is a ZIP.
function readLimits(zone) {
    let limits = { types: [], archive: { extensions: [".zip"], max_bytes: null } };
    try {
        limits = JSON.parse(zone.dataset.limits || "null") || limits;
    } catch (error) {
        console.error("The limits of the upload could not be read:", error);
    }
    const lower = (name) => String(name || "").toLowerCase();
    const isArchive = (name) => limits.archive.extensions.some((extension) => lower(name).endsWith(extension));
    const typeFor = (name) => limits.types.find(
        (type) => type.extensions.includes("*") || type.extensions.some((extension) => lower(name).endsWith(extension)),
    ) || null;
    const accepted = limits.types.some((type) => type.extensions.includes("*"))
        ? null
        : [...limits.types.flatMap((type) => type.extensions), ...limits.archive.extensions].join(",");
    const largest = Math.max(0, ...limits.types.map((type) => type.max_bytes || 0), limits.archive.max_bytes || 0);
    return { limits, isArchive, typeFor, accepted, largest };
}

export function initializeUploadZone() {
    const zone = document.querySelector("[data-hubfile-upload]");
    if (!zone) return;

    const csrfToken = zone.dataset.csrfToken;
    const uploadId = zone.dataset.uploadId;
    const { limits, isArchive, typeFor, accepted, largest } = readLimits(zone);
    const jsonHeaders = { "Content-Type": "application/json", "X-CSRFToken": csrfToken };
    const previews = zone.querySelector("[data-hubfile-previews]");
    const pages = zone.querySelector("[data-hubfile-pages]");
    const clearButton = zone.querySelector("[data-hubfile-clear]");
    const registry = window.SPLENT && window.SPLENT.dataset ? window.SPLENT.dataset.uploads : null;
    let clearing = false;
    let currentPage = 1;

    const drop = zone.querySelector("[data-hubfile-drop]");
    const select = zone.querySelector("[data-hubfile-select]");
    if (!select) return; // the hub takes no files: the zone says so

    const dropzone = new Dropzone(drop, {
        url: zone.dataset.uploadUrl,
        headers: { "X-CSRFToken": csrfToken },
        autoProcessQueue: true,
        acceptedFiles: accepted,
        // In MiB, as Dropzone counts it; each type's own limit is checked
        // in accept below.
        maxFilesize: largest ? largest / (1024 * 1024) : null,
        dictFileTooBig: "The file is larger than an upload takes.",
        dictInvalidFileType: "This hub does not take files of this kind.",
        parallelUploads: 20,
        previewTemplate: previewTemplate(),
        previewsContainer: previews,
        clickable: select,
        accept: function (file, done) {
            if (isArchive(file.name)) {
                const limit = limits.archive.max_bytes;
                if (limit && file.size > limit) {
                    done(`${file.name} is ${sizeText(file.size)}, more than the ${sizeText(limit)} a ZIP may have.`);
                    return;
                }
                done();
                return;
            }
            const type = typeFor(file.name);
            if (!type) {
                done(`${file.name} is not a file this hub takes.`);
                return;
            }
            if (type.max_bytes && file.size > type.max_bytes) {
                done(`${file.name} is ${sizeText(file.size)}, more than the ${sizeText(type.max_bytes)} a ${type.label} may have.`);
                return;
            }
            const loose = this.files.filter((f) => !isArchive(f.name));
            if (loose.length > MAX_LOOSE_FILES) {
                done(`You tried to upload more than ${MAX_LOOSE_FILES} files. Please use a ZIP instead.`);
            } else {
                done();
            }
        },
    });

    // ── The upload contract ──────────────────────────────────────────────

    const provider = {
        files: () => dropzone.files.map((file) => ({
            name: file.name,
            status: CONTRACT_STATUS[file.status] || "queued",
            message: file.status === Dropzone.ERROR ? file.errorMessage || "Upload failed" : "",
        })),
        hasErrors: () => dropzone.files.some((file) => file.status === Dropzone.ERROR || file.status === Dropzone.CANCELED),
        // What the form sends: the upload and the parts the dataset takes,
        // the files staged on the server, in the order of the list.
        manifest: () => ({
            upload_id: uploadId,
            parts: dropzone.files.filter((file) => file.status === Dropzone.SUCCESS && file.part).map((file) => file.part),
        }),
    };

    function changed() {
        if (registry) registry.changed();
    }

    ["addedfile", "removedfile", "processing", "success", "error", "canceled", "complete"].forEach((event) => {
        dropzone.on(event, changed);
    });

    // ── Pages of the list ────────────────────────────────────────────────

    function renderPages() {
        const totalPages = Math.max(1, Math.ceil(dropzone.files.length / FILES_PER_PAGE));
        if (currentPage > totalPages) currentPage = totalPages;

        dropzone.files.forEach((file, index) => {
            if (!file.previewElement) return;
            const page = Math.floor(index / FILES_PER_PAGE) + 1;
            file.previewElement.classList.toggle("d-none", page !== currentPage);
        });

        pages.replaceChildren();
        pages.hidden = dropzone.files.length <= FILES_PER_PAGE;
        if (pages.hidden) return;

        const item = (label, page, { disabled = false, active = false, ariaLabel = null } = {}) => {
            const li = document.createElement("li");
            li.className = `page-item${disabled ? " disabled" : ""}${active ? " active" : ""}`;
            const button = document.createElement("button");
            button.type = "button";
            button.className = "page-link";
            button.textContent = label;
            if (ariaLabel) button.setAttribute("aria-label", ariaLabel);
            if (active) button.setAttribute("aria-current", "page");
            button.disabled = disabled;
            button.addEventListener("click", () => {
                currentPage = page;
                renderPages();
            });
            li.append(button);
            return li;
        };

        pages.append(item("«", currentPage - 1, { disabled: currentPage === 1, ariaLabel: "Previous page" }));
        for (let page = 1; page <= totalPages; page++) {
            pages.append(item(String(page), page, { active: page === currentPage }));
        }
        pages.append(item("»", currentPage + 1, { disabled: currentPage === totalPages, ariaLabel: "Next page" }));
    }

    function refreshList() {
        clearButton.hidden = dropzone.files.length === 0;
        renderPages();
    }

    // ── Files staged without Dropzone (an import, GitHub) ────────────────

    // Adds a file that is already staged in the upload, as the part the
    // server knows it by, as if Dropzone had uploaded it.
    function addStagedFile({ name, part, size = 0, label = null }) {
        const file = {
            name,
            size,
            accepted: true,
            status: Dropzone.SUCCESS,
            uploadedToServer: true,
            staged: true,
            upload: { uuid: part },
        };
        dropzone.files.push(file);
        dropzone.emit("addedfile", file);
        // Dropzone writes "0 b" for a size it was not told.
        if (!size) file.previewElement?.querySelector("[data-dz-size]")?.replaceChildren();
        if (label) badge(file, label, "info");
        dropzone.emit("success", file, { part });
        dropzone.emit("complete", file);
    }

    // ── Dropzone's events ────────────────────────────────────────────────

    dropzone.on("addedfile", function (file) {
        file.upload = file.upload || {};
        if (!file.upload.uuid) file.upload.uuid = newUuid();
        refreshList();

        // A file that did not come through the browser has nothing to read.
        if (file.staged || !(file instanceof Blob)) return;

        // The check of the file's type, before the server sees the file.
        const type = isArchive(file.name) ? null : typeFor(file.name);
        const check = type ? fileCheck(type.name) : null;
        if (check) {
            const reader = new FileReader();
            reader.onload = (event) => {
                const syntax = file.previewElement && file.previewElement.querySelector("[data-hubfile-syntax]");
                try {
                    check(event.target.result);
                    badge(file, "Valid syntax", "success");
                } catch (error) {
                    if (!syntax) return;
                    const alert = document.createElement("div");
                    alert.className = "alert alert-danger small py-2 px-3 mt-2 mb-0";
                    const strong = document.createElement("strong");
                    strong.textContent = "Error:";
                    alert.append(strong, ` ${error.message}`);
                    syntax.append(alert);
                }
            };
            reader.readAsText(file);
        }
    });

    // The upload and the part each file goes in.
    dropzone.on("sending", function (file, xhr, formData) {
        formData.append("upload_id", uploadId);
        formData.append("uuid", file.upload.uuid);
    });

    dropzone.on("success", function (file, response) {
        // The backend answers { part, files }: the part it staged the file
        // as, and what it staged of it (the files of a ZIP).
        file.part = (response && response.part) || file.upload.uuid;
        file.uploadedToServer = true;
        file.previewElement?.querySelector(".hubfile-upload-progress")?.classList.add("d-none");
        const staged = (response && response.files) || [];
        if (isArchive(file.name) && staged.length) {
            badge(file, `${staged.length} file${staged.length > 1 ? "s" : ""}`, "secondary");
        }
    });

    dropzone.on("error", function (file, message) {
        file.errorMessage = errorText(message);
        const element = file.previewElement;
        if (!element) return;
        element.classList.add("hubfile-upload-error");
        element.querySelector(".hubfile-upload-progress")?.classList.add("d-none");
        // Dropzone writes an object answer as "[object Object]".
        element.querySelectorAll("[data-dz-errormessage]").forEach((node) => {
            node.textContent = file.errorMessage;
        });
    });

    // Delete on server
    dropzone.on("removedfile", function (file) {
        refreshList();
        if (clearing || !file.uploadedToServer) return;
        fetch(zone.dataset.deleteUrl, {
            method: "POST",
            headers: jsonHeaders,
            body: JSON.stringify({ upload_id: uploadId, part: file.part }),
        })
            .then((response) => {
                if (!response.ok) throw new Error("Error deleting file from server");
            })
            .catch((error) => console.error("Error deleting the file:", error));
    });

    // "Clear all": empties the upload at once.
    clearButton.addEventListener("click", function (event) {
        event.preventDefault();
        fetch(zone.dataset.clearUrl, { method: "POST", headers: jsonHeaders, body: JSON.stringify({ upload_id: uploadId }) })
            .catch((error) => console.error("Error cleaning backend:", error));
        clearing = true;
        dropzone.removeAllFiles(true);
        clearing = false;
        refreshList();
    });

    // ── Start ────────────────────────────────────────────────────────────

    let preloaded = [];
    try {
        preloaded = JSON.parse(zone.dataset.preloaded || "[]");
    } catch (error) {
        console.error("The staged files could not be read:", error);
    }
    preloaded.forEach((info) => addStagedFile({
        name: info.name,
        part: info.part,
        size: info.size || 0,
        // The page names where they came from: an import, or an upload the
        // form had staged before (dataset's form memory).
        label: info.label || "Imported",
    }));

    initializeGithubUpload(zone.querySelector("[data-hubfile-github]"), {
        csrfToken,
        uploadId,
        newPart: newUuid,
        takes: (name) => Boolean(typeFor(name)),
        addStagedFile,
    });

    refreshList();
    if (registry) {
        registry.register(provider);
    } else {
        console.warn("The page has no upload contract: the form cannot see the files of this zone.");
    }
}
