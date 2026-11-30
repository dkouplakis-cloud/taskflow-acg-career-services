
"use strict";

/**
 * TaskFlow | ACG Career Services
 * Reciprocal project team selection.
 *
 * Enhance Django's existing manager and collaborator
 * fields without replacing server-side validation.
 */

function initializeProjectTeamSelection() {

    const form = document.querySelector(".project-form");

    if (!form) {
        return;
    }

    const managerSelect = form.querySelector(
        'select[name="project_manager"]'
    );

    const dropdown = form.querySelector(
        "#project-collaborator-dropdown"
    );

    const summary = form.querySelector(
        "#project-collaborator-summary"
    );

    const selection = form.querySelector(
        "#project-collaborator-selection"
    );

    const emptyState = form.querySelector(
        "#project-collaborator-empty"
    );

    if (
        !managerSelect ||
        !dropdown ||
        !summary ||
        !selection ||
        !emptyState
    ) {
        return;
    }

    // Retain references to Django's original form controls.
    const collaboratorOptions = Array.from(
        form.querySelectorAll(".project-collaborator-option")
    ).map((element) => ({

        element,

        checkbox: element.querySelector(
            'input[name="collaborators"]'
        ),

        name: element.querySelector(
            ".collaborator-name"
        )?.textContent.trim() || ""

    })).filter((option) => option.checkbox);

    const managerOptions = Array.from(
        managerSelect.options
    );

    /**
     * Synchronize both assignment controls.
     *
     * A manager cannot be a collaborator, and selected
     * collaborators cannot become managers until deselected.
     */
    function synchronizeTeamSelection() {

        const managerId = managerSelect.value;

        const selectedCollaborators = collaboratorOptions.filter(
            (option) => option.checkbox.checked
        );

        const selectedIds = new Set(
            selectedCollaborators.map(
                (option) => option.checkbox.value
            )
        );

        let availableCount = 0;

        // Exclude the current manager from collaborators.
        collaboratorOptions.forEach((option) => {

            const isManager = (
                managerId !== "" &&
                option.checkbox.value === managerId
            );

            // Preserve a conflicting submitted selection
            // so that the user can see and correct it.
            const shouldExclude = (
                isManager && !option.checkbox.checked
            );

            option.checkbox.disabled = shouldExclude;
            option.element.hidden = shouldExclude;

            if (!shouldExclude) {
                availableCount += 1;
            }

        });

        // Exclude selected collaborators from manager options.
        managerOptions.forEach((option) => {

            if (option.value === "") {
                return;
            }

            // Preserve the currently selected manager
            // when correcting a server-rejected submission.
            const shouldExclude = (
                selectedIds.has(option.value) &&
                option.value !== managerId
            );

            option.disabled = shouldExclude;
            option.hidden = shouldExclude;

        });

        const count = selectedCollaborators.length;

        // Display the current selection count.
        if (count === 0) {

            summary.textContent = "Select collaborators";

        } else {

            summary.textContent = (
                `${count} collaborator${count === 1 ? "" : "s"} selected`
            );

        }

        // Display selected team members even when the
        // collaborator dropdown is collapsed.
        selection.textContent = count > 0
            ? selectedCollaborators.map(
                (option) => option.name
            ).join(", ")
            : "";

        selection.hidden = count === 0;

        emptyState.hidden = availableCount !== 0;
    }

    // Apply changes immediately in either direction.
    managerSelect.addEventListener(
        "change",
        synchronizeTeamSelection
    );

    collaboratorOptions.forEach((option) => {

        option.checkbox.addEventListener(
            "change",
            synchronizeTeamSelection
        );

    });

    // Restore existing assignments when editing a project
    // or returning from a server-side validation error.
    synchronizeTeamSelection();

    const hasValidationErrors = Boolean(
        form.querySelector(".field-error, .form-errors")
    );

    const hasConflictingSelection = collaboratorOptions.some(
        (option) => (
            option.checkbox.checked &&
            option.checkbox.value === managerSelect.value
        )
    );

    // Keep invalid submissions expanded for correction.
    // Otherwise, start with a compact dropdown.
    dropdown.open = (
        hasValidationErrors || hasConflictingSelection
    );

    console.info(
        "Project team selection initialized."
    );
}

if (document.readyState === "loading") {

    document.addEventListener(
        "DOMContentLoaded",
        initializeProjectTeamSelection
    );

} else {

    initializeProjectTeamSelection();

}