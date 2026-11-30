
"use strict";

/**
 * TaskFlow | ACG Career Services
 * Project Board drag-and-drop.
 *
 * Reuses the existing CSRF-protected status form.
 * Django remains responsible for authorization,
 * validation and persistent task status changes.
 */

function initializeProjectBoard() {

    if (!document.querySelector(".tf-taskboard")) {
        return;
    }

    document.documentElement.classList.add(
        "tf-board-enhanced"
    );

    const validStatuses = new Set([
        "pending",
        "in_progress",
        "completed"
    ]);

    let draggedCard = null;

    /**
     * Remove temporary drag-and-drop styling.
     */
    function clearDropTargets() {

        document.querySelectorAll(
            ".tf-taskboard-column.is-drop-target"
        ).forEach((column) => {

            column.classList.remove(
                "is-drop-target"
            );

        });

    }

    function resetDragState() {

        if (draggedCard) {

            draggedCard.classList.remove(
                "is-dragging"
            );

        }

        clearDropTargets();
        draggedCard = null;

    }

    /**
     * Validate the destination before allowing a drop.
     */
    function isValidDestination(column) {

        if (
            !draggedCard ||
            !draggedCard.isConnected ||
            !column
        ) {
            return false;
        }

        const sourceColumn = draggedCard.closest(
            ".tf-taskboard-column"
        );

        return (
            sourceColumn !== null &&
            sourceColumn !== column &&
            validStatuses.has(column.dataset.status)
        );

    }

    /**
     * Begin dragging only from an authorized drag handle.
     *
     * Event delegation ensures that newly filtered
     * Board cards also support drag-and-drop.
     */
    document.addEventListener("dragstart", (event) => {

        const handle = event.target.closest(
            ".tf-taskboard-drag-handle"
        );

        if (!handle || !event.dataTransfer) {
            return;
        }

        const card = handle.closest(
            ".tf-taskboard-card"
        );

        const form = card?.querySelector(
            ".tf-taskboard-status-form"
        );

        if (!card || !form) {

            event.preventDefault();
            return;

        }

        resetDragState();

        draggedCard = card;

        event.dataTransfer.effectAllowed = "move";

        event.dataTransfer.setData(
            "text/plain",
            card.dataset.taskId
        );

        card.classList.add("is-dragging");

    });

    /**
     * Highlight a valid destination column.
     */
    document.addEventListener("dragover", (event) => {

        if (!draggedCard) {
            return;
        }

        const column = event.target.closest(
            ".tf-taskboard-column"
        );

        clearDropTargets();

        if (!isValidDestination(column)) {
            return;
        }

        event.preventDefault();

        if (event.dataTransfer) {
            event.dataTransfer.dropEffect = "move";
        }

        column.classList.add(
            "is-drop-target"
        );

    });

    /**
     * Submit the existing status form when a task
     * is dropped into another status column.
     */
    document.addEventListener("drop", (event) => {

        if (!draggedCard) {
            return;
        }

        const column = event.target.closest(
            ".tf-taskboard-column"
        );

        if (!isValidDestination(column)) {

            resetDragState();
            return;

        }

        event.preventDefault();

        const form = draggedCard.querySelector(
            ".tf-taskboard-status-form"
        );

        const statusSelect = form?.querySelector(
            'select[name="status"]'
        );

        const destinationStatus = column.dataset.status;

        resetDragState();

        if (!form || !statusSelect) {
            return;
        }

        statusSelect.value = destinationStatus;

        // Submit through the existing native form,
        // preserving CSRF protection and validation.
        form.requestSubmit();

    });

    /**
     * Clean up after successful or cancelled dragging.
     */
    document.addEventListener(
        "dragend",
        resetDragState
    );

    console.info(
        "Project Board drag-and-drop initialized."
    );

}

if (document.readyState === "loading") {

    document.addEventListener(
        "DOMContentLoaded",
        initializeProjectBoard
    );

} else {

    initializeProjectBoard();

}