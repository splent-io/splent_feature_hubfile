// The import from GitHub of the upload zone. A path to a file the hub takes
// (takes(name), from the zone's limits) is one file, downloaded at once; any
// other path is a folder, whose files the hub takes are listed to pick from
// first. Each file is staged in the zone's upload (uploadId) as a part of its
// own, checked as a dropped file is, and addStagedFile() puts it in the
// zone's list. Everything that comes back (file names of a repository, the
// server's messages) goes in as text.

const STATUS_TONES = {
    info: "text-muted",
    success: "text-success",
    warning: "text-warning",
    error: "text-danger",
};

export function initializeGithubUpload(root, { addStagedFile, csrfToken, uploadId, newPart, takes }) {
    if (!root) return;

    const repoInput = root.querySelector("#github_repo_url");
    const branchInput = root.querySelector("#github_branch");
    const pathInput = root.querySelector("#github_path");
    const button = root.querySelector("#github_upload_btn");
    const statusDiv = root.querySelector("#github_upload_status");
    const listContainer = root.querySelector("#github_file_list_container");
    const fileList = root.querySelector("#github_file_list");
    const idleLabel = button.textContent.trim();
    let resetTimer = null;

    // The folder whose files are offered, while they are.
    let listing = null;

    function showStatus(message, type) {
        statusDiv.className = `mt-3 small ${STATUS_TONES[type] || "text-muted"}`;
        statusDiv.textContent = message;
    }

    function setBusy(label) {
        button.disabled = true;
        const spinner = document.createElement("span");
        spinner.className = "spinner-border spinner-border-sm me-2";
        spinner.setAttribute("aria-hidden", "true");
        button.replaceChildren(spinner, label);
    }

    function setIdle(label = listing ? "Download selected files" : idleLabel) {
        button.disabled = false;
        button.textContent = label;
    }

    function reset({ clearInputs = false } = {}) {
        clearTimeout(resetTimer);
        listing = null;
        fileList.replaceChildren();
        listContainer.hidden = true;
        statusDiv.textContent = "";
        statusDiv.className = "mt-3 small";
        if (clearInputs) {
            repoInput.value = "";
            branchInput.value = "main";
            pathInput.value = "";
        }
        setIdle(idleLabel);
    }

    async function post(url, payload) {
        const response = await fetch(url, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-Requested-With": "XMLHttpRequest",
                "X-CSRFToken": csrfToken,
            },
            body: JSON.stringify(payload),
        });
        let data = null;
        try {
            data = await response.json();
        } catch (error) {
            data = null;
        }
        return { response, data };
    }

    // One file, by its path in the repository.
    async function downloadFile(repoUrl, branch, filePath) {
        const { response, data } = await post(root.dataset.fileUrl, {
            upload_id: uploadId,
            uuid: newPart(),
            github_url: repoUrl,
            branch,
            file_path: filePath,
        });
        if (!data) throw new Error(`Server error: Invalid response (Status ${response.status})`);
        if (!response.ok) throw new Error(data.message || "Failed to download file");
        if (!data.part) throw new Error("Server error: No file in response");
        const size = (data.files || []).reduce((total, file) => total + (file.size || 0), 0);
        addStagedFile({ name: filePath.split("/").pop(), part: data.part, size });
    }

    async function importSingleFile(repoUrl, branch, filePath) {
        setBusy("Downloading...");
        showStatus("Downloading from GitHub...", "info");
        try {
            await downloadFile(repoUrl, branch, filePath);
            reset({ clearInputs: true });
            showStatus(`${filePath.split("/").pop()} downloaded successfully from GitHub`, "success");
        } catch (error) {
            console.error("GitHub upload error:", error);
            showStatus(error.message, "error");
            setIdle();
        }
    }

    function showFileList(files) {
        fileList.replaceChildren();
        files.forEach((name, index) => {
            const row = document.createElement("div");
            row.className = "form-check mb-2";
            const checkbox = document.createElement("input");
            checkbox.className = "form-check-input github-file-checkbox";
            checkbox.type = "checkbox";
            checkbox.id = `github_file_${index}`;
            checkbox.value = name;
            checkbox.checked = true;
            const label = document.createElement("label");
            label.className = "form-check-label";
            label.htmlFor = checkbox.id;
            label.textContent = name;
            row.append(checkbox, label);
            fileList.append(row);
        });
        listContainer.hidden = false;
    }

    async function listFolder(repoUrl, branch, folderPath) {
        setBusy("Listing files...");
        showStatus("Fetching files from GitHub...", "info");
        try {
            const { response, data } = await post(root.dataset.listUrl, {
                github_url: repoUrl,
                branch,
                folder_path: folderPath,
            });
            if (!data) throw new Error(`Server error: Invalid response (Status ${response.status})`);
            if (!response.ok) throw new Error(data.message || "Failed to list files");
            if (!data.files || data.files.length === 0) throw new Error("No files this hub takes in this folder");

            listing = { repoUrl, branch, folderPath };
            showFileList(data.files);
            showStatus(`Found ${data.files.length} file(s). Select which ones to download.`, "info");
        } catch (error) {
            console.error("Error listing files:", error);
            showStatus(error.message, "error");
        } finally {
            setIdle();
        }
    }

    async function downloadSelected() {
        const selected = Array.from(fileList.querySelectorAll(".github-file-checkbox:checked")).map((box) => box.value);
        if (selected.length === 0) {
            showStatus("Please select at least one file", "error");
            return;
        }

        const { repoUrl, branch, folderPath } = listing;
        setBusy(`Downloading ${selected.length} file(s)...`);
        showStatus(`Downloading ${selected.length} file(s)...`, "info");

        const errors = [];
        let downloaded = 0;
        for (const name of selected) {
            const filePath = folderPath.endsWith("/") ? `${folderPath}${name}` : `${folderPath}/${name}`;
            try {
                await downloadFile(repoUrl, branch, filePath);
                downloaded++;
            } catch (error) {
                console.error(`Error downloading ${name}:`, error);
                errors.push(`${name}: ${error.message}`);
            }
        }

        if (downloaded === 0) {
            showStatus(`Failed to download files: ${errors.join("; ")}`, "error");
            setIdle();
            return;
        }
        showStatus(
            `Downloaded ${downloaded} file(s) successfully${errors.length > 0 ? `. Failed: ${errors.length}` : ""}`,
            errors.length > 0 ? "warning" : "success",
        );
        setIdle();
        // Ready for the next import after a moment.
        resetTimer = setTimeout(() => reset({ clearInputs: true }), 2000);
    }

    button.addEventListener("click", async (event) => {
        event.preventDefault();
        if (listing) {
            await downloadSelected();
            return;
        }

        const repoUrl = repoInput.value.trim();
        const branch = branchInput.value.trim() || "main";
        const path = pathInput.value.trim();
        if (!repoUrl) {
            showStatus("Repository URL is required", "error");
            return;
        }
        if (!path) {
            showStatus("Path is required", "error");
            return;
        }

        if (takes(path.split("/").pop())) {
            await importSingleFile(repoUrl, branch, path);
        } else {
            await listFolder(repoUrl, branch, path);
        }
    });

    // Another repository, branch or path starts over.
    [repoInput, branchInput, pathInput].forEach((input) => input.addEventListener("input", () => reset()));
}
