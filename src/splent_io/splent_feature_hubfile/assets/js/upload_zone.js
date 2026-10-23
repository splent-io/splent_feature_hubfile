import Dropzone from "dropzone";
import { FeatureModel } from "uvl-parser";

import { initializeGithubUpload } from "./github_upload.js";

// The upload zone of dataset's upload form (templates/hooks/upload_zone.html):
// a Dropzone that stages each file in the user's temporary folder as soon as
// it is dropped, and the provider of dataset's upload contract, which tells
// the form's steps what the zone holds. dataset defines the contract
// (window.SPLENT.dataset.uploads, assets/js/upload_contract.js there) and this
// feature implements it, so hubfile requires dataset and never the reverse.

// No element is made a dropzone by its class: this script makes the one zone.
Dropzone.autoDiscover = false;

const FILES_PER_PAGE = 5;
const MAX_ZIP_BYTES = 100 * 1000 * 1000; // 100 MB decimal
const MAX_UVL_FILES = 20;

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

export function initializeUploadZone() {
    const zone = document.querySelector("[data-hubfile-upload]");
    if (!zone) return;

    const csrfToken = zone.dataset.csrfToken;
    const jsonHeaders = { "Content-Type": "application/json", "X-CSRFToken": csrfToken };
    const previews = zone.querySelector("[data-hubfile-previews]");
    const pages = zone.querySelector("[data-hubfile-pages]");
    const clearButton = zone.querySelector("[data-hubfile-clear]");
    const registry = window.SPLENT && window.SPLENT.dataset ? window.SPLENT.dataset.uploads : null;
    let clearing = false;
    let currentPage = 1;

    const dropzone = new Dropzone(zone.querySelector("[data-hubfile-drop]"), {
        url: zone.dataset.uploadUrl,
        headers: { "X-CSRFToken": csrfToken },
        autoProcessQueue: true,
        acceptedFiles: ".uvl,.zip",
        parallelUploads: 20,
        previewTemplate: previewTemplate(),
        previewsContainer: previews,
        clickable: zone.querySelector("[data-hubfile-select]"),
        accept: function (file, done) {
            if (file.name.toLowerCase().endsWith(".zip") && file.size > MAX_ZIP_BYTES) {
                const sizeMB = (file.size / 1000000).toFixed(1);
                done(`ZIP file too big (${sizeMB} MB). Max size is 100 MB.`);
                return;
            }
            const uvlFiles = this.files.filter((f) => f.name?.toLowerCase().endsWith(".uvl"));
            if (uvlFiles.length > MAX_UVL_FILES) {
                done(`You tried to upload more than ${MAX_UVL_FILES} .uvl files. Please use a ZIP instead.`);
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

    // Adds a file that is already in the temporary folder, under the name
    // the server gave it, as if Dropzone had uploaded it.
    function addStagedFile({ name, serverFilename, size = 0, uuid = null, label = null }) {
        const file = {
            name,
            size,
            accepted: true,
            status: Dropzone.SUCCESS,
            uploadedToServer: true,
            serverFilename,
            staged: true,
            upload: { uuid: uuid || newUuid() },
        };
        dropzone.files.push(file);
        dropzone.emit("addedfile", file);
        // Dropzone writes "0 b" for a size it was not told.
        if (!size) file.previewElement?.querySelector("[data-dz-size]")?.replaceChildren();
        if (label) badge(file, label, "info");
        dropzone.emit("success", file, { filename: serverFilename });
        dropzone.emit("complete", file);
    }

    // ── Dropzone's events ────────────────────────────────────────────────

    dropzone.on("addedfile", function (file) {
        file.upload = file.upload || {};
        if (!file.upload.uuid) file.upload.uuid = newUuid();
        refreshList();

        // A file that did not come through the browser has nothing to read.
        if (file.staged || !(file instanceof Blob)) return;

        // Syntactic validation of .uvl files, before the server sees them.
        if ((file.name.split(".").pop() || "").toLowerCase() === "uvl") {
            const reader = new FileReader();
            reader.onload = (event) => {
                const syntax = file.previewElement && file.previewElement.querySelector("[data-hubfile-syntax]");
                try {
                    new FeatureModel(event.target.result).getFeatureModel();
                    badge(file, "Valid syntax", "success");
                } catch (error) {
                    if (!syntax) return;
                    const alert = document.createElement("div");
                    alert.className = "alert alert-danger small py-2 px-3 mt-2 mb-0";
                    const strong = document.createElement("strong");
                    strong.textContent = "Error:";
                    alert.append(strong, ` Syntax error: ${error.message}`);
                    syntax.append(alert);
                }
            };
            reader.readAsText(file);
        }
    });

    // Attach uuid on upload
    dropzone.on("sending", function (file, xhr, formData) {
        formData.append("uuid", file.upload.uuid);
    });

    dropzone.on("success", function (file, response) {
        // The backend answers { filename: "..." }, the name in the folder.
        file.serverFilename = response && response.filename;
        file.uploadedToServer = true;
        file.previewElement?.querySelector(".hubfile-upload-progress")?.classList.add("d-none");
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
            body: JSON.stringify({ filename: file.serverFilename, uuid: file.upload.uuid }),
        })
            .then((response) => {
                if (!response.ok) throw new Error("Error deleting file from server");
            })
            .catch((error) => console.error("Error deleting the file:", error));
    });

    // "Clear all": empties the temporary folder at once.
    clearButton.addEventListener("click", function (event) {
        event.preventDefault();
        fetch(zone.dataset.clearUrl, { method: "POST", headers: { "X-CSRFToken": csrfToken } })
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
        serverFilename: info.serverFilename,
        size: info.size || 0,
        uuid: info.uuid,
        label: "Imported",
    }));

    initializeGithubUpload(zone.querySelector("[data-hubfile-github]"), {
        csrfToken,
        addStagedFile: (serverFilename, name) => addStagedFile({ name, serverFilename }),
    });

    refreshList();
    if (registry) {
        registry.register(provider);
    } else {
        console.warn("The page has no upload contract: the form cannot see the files of this zone.");
    }
}
