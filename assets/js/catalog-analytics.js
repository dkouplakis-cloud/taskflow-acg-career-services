
"use strict";

/**
 * TaskFlow | ACG Career Services
 * Administrator business analytics.
 *
 * Progressively enhance server-rendered reports using
 * the protected JSON endpoint and native SVG charts.
 */

(() => {

    const dashboard = document.querySelector(
        "#business-analytics"
    );

    if (!dashboard) {
        return;
    }

    const form = dashboard.querySelector(
        "#analytics-filter-form"
    );

    const report = dashboard.querySelector(
        "#analytics-report"
    );

    const status = dashboard.querySelector(
        "#analytics-status"
    );

    // Preserve ordinary form submission when the
    // server has rendered an invalid or unavailable report.
    if (!form || !report || !status) {
        return;
    }

    const endpoint = dashboard.dataset.analyticsEndpoint;

    const SVG_NS = "http://www.w3.org/2000/svg";

    const REQUEST_TIMEOUT = 15000;

    const FILTER_NAMES = [
        "start_date",
        "end_date",
        "category",
    ];

    let pending = false;


    /**
     * Create an SVG element with geometric attributes.
     *
     * Visual styling remains in the external stylesheet.
     */
    function createSvgElement(tag, attributes = {}) {

        const element = document.createElementNS(
            SVG_NS,
            tag
        );

        Object.entries(attributes).forEach(
            ([name, value]) => {

                element.setAttribute(
                    name,
                    String(value)
                );

            }
        );

        return element;
    }


    /**
     * Display accessible request feedback.
     */
    function setStatus(message, isError = false) {

        status.textContent = message;

        status.classList.toggle(
            "is-error",
            isError
        );
    }


    /**
     * Create a meaningful chart empty state.
     */
    function renderEmptyChart(container, message) {

        const paragraph = document.createElement("p");

        paragraph.className = "ba-chart-empty";

        paragraph.textContent = message;

        container.replaceChildren(paragraph);
    }


    /**
     * Verify numerical chart data before rendering.
     */
    function isValidCount(value) {

        return Number.isSafeInteger(value)
            && value >= 0;
    }


    /**
     * Retrieve and validate a nested report metric.
     */
    function readMetric(data, path) {

        return path.split(".").reduce(
            (value, key) => value?.[key],
            data
        );
    }


    /**
     * Convert a report metric into readable text.
     */
    function formatMetric(value, format) {

        if (value === null) {
            return "—";
        }

        if (format === "currency") {
            return `€${value}`;
        }

        if (format === "percentage") {
            return `${value}%`;
        }

        return String(value);
    }


    /**
     * Keep all server-rendered metric elements synchronized.
     */
    function updateMetrics(data) {

        report.querySelectorAll(
            "[data-metric]"
        ).forEach((element) => {

            const value = readMetric(
                data,
                element.dataset.metric
            );

            element.textContent = formatMetric(
                value,
                element.dataset.format
            );
        });
    }


    /**
     * Render a horizontal distribution chart.
     *
     * Bar geometry uses SVG attributes rather than
     * dynamically inserted inline CSS.
     */
    function renderBarChart(selector, rows, emptyMessage) {

        const container = dashboard.querySelector(selector);

        if (!container) {
            return;
        }

        const maximum = Math.max(
            0,
            ...rows.map((row) => row.count)
        );

        if (rows.length === 0 || maximum === 0) {

            renderEmptyChart(
                container,
                emptyMessage
            );

            return;
        }

        const chart = document.createElement("div");

        chart.className = "ba-chart-bars";

        // The accompanying data table provides the
        // accessible equivalent of the visual chart.
        chart.setAttribute("aria-hidden", "true");

        rows.forEach((item) => {

            const row = document.createElement("div");

            row.className = "ba-chart-row";

            const heading = document.createElement("div");

            heading.className = "ba-chart-label";

            const label = document.createElement("span");

            label.textContent = item.label;

            const count = document.createElement("strong");

            count.textContent = String(item.count);

            heading.append(label, count);

            const svg = createSvgElement("svg", {
                viewBox: "0 0 1000 14",
                preserveAspectRatio: "none",
                focusable: "false",
            });

            const track = createSvgElement("rect", {
                x: 0,
                y: 0,
                width: 1000,
                height: 14,
                class: "ba-chart-track",
            });

            const fill = createSvgElement("rect", {
                x: 0,
                y: 0,
                width: (item.count / maximum) * 1000,
                height: 14,
                class: "ba-chart-fill",
            });

            svg.append(track, fill);

            row.append(heading, svg);

            chart.appendChild(row);
        });

        container.replaceChildren(chart);
    }


    /**
     * Render a daily trend chart with integer axes.
     *
     * Zero-activity days are retained. The accessible
     * table remains available beneath the chart.
     */
    function renderTrendChart(
        selector,
        rows,
        emptyMessage
    ) {

        const container = dashboard.querySelector(selector);

        if (!container) {
            return;
        }

        const maximum = Math.max(
            0,
            ...rows.map((row) => row.count)
        );

        if (rows.length === 0 || maximum === 0) {

            renderEmptyChart(
                container,
                emptyMessage
            );

            return;
        }

        const width = 400;
        const height = 190;

        const left = 44;
        const right = 18;
        const top = 14;
        const bottom = 34;

        const plotWidth = width - left - right;

        const plotHeight = height - top - bottom;

        const baseline = top + plotHeight;

        // Use integer tick intervals for event counts.
        const step = Math.max(
            1,
            Math.ceil(maximum / 4)
        );

        const axisMaximum = Math.ceil(
            maximum / step
        ) * step;

        const svg = createSvgElement("svg", {
            viewBox: `0 0 ${width} ${height}`,
            "aria-hidden": "true",
            focusable: "false",
        });

        function xPosition(index) {

            if (rows.length === 1) {
                return left + plotWidth / 2;
            }

            return left
                + (index / (rows.length - 1))
                * plotWidth;
        }

        function yPosition(count) {

            return baseline
                - (count / axisMaximum)
                * plotHeight;
        }

        // Draw horizontal gridlines and count labels.
        for (
            let value = 0;
            value <= axisMaximum;
            value += step
        ) {

            const y = yPosition(value);

            svg.appendChild(
                createSvgElement("line", {
                    x1: left,
                    x2: width - right,
                    y1: y,
                    y2: y,
                    class: "ba-chart-gridline",
                })
            );

            const label = createSvgElement("text", {
                x: left - 8,
                y: y + 4,
                "text-anchor": "end",
                class: "ba-chart-axis-label",
            });

            label.textContent = new Intl.NumberFormat(
                "en",
                { notation: "compact" }
            ).format(value);

            svg.appendChild(label);
        }

        // Draw a limited number of date labels to
        // avoid overlapping text on smaller screens.
        const labelIndexes = new Set([
            0,
            Math.floor((rows.length - 1) / 2),
            rows.length - 1,
        ]);

        labelIndexes.forEach((index) => {

            const label = createSvgElement("text", {
                x: xPosition(index),
                y: height - 10,
                "text-anchor": "middle",
                class: "ba-chart-axis-label",
            });

            label.textContent = rows[index].date.slice(5);

            svg.appendChild(label);
        });

        const points = rows.map((row, index) => ({
            x: xPosition(index),
            y: yPosition(row.count),
        }));

        const lineCoordinates = points.map(
            (point) => `${point.x},${point.y}`
        ).join(" ");

        // Add a subtle area beneath multi-day trends.
        if (points.length > 1) {

            const first = points[0];

            const last = points[points.length - 1];

            svg.appendChild(
                createSvgElement("polygon", {
                    points:
                        `${first.x},${baseline} `
                        + lineCoordinates
                        + ` ${last.x},${baseline}`,
                    class: "ba-chart-area",
                })
            );

            svg.appendChild(
                createSvgElement("polyline", {
                    points: lineCoordinates,
                    class: "ba-chart-line",
                })
            );
        }

        // Highlight recorded activity with visible points.
        points.forEach((point, index) => {

            if (
                rows[index].count === 0
                && rows.length > 1
            ) {
                return;
            }

            const marker = createSvgElement("circle", {
                cx: point.x,
                cy: point.y,
                r: 3.5,
                class: "ba-chart-point",
            });

            const tooltip = createSvgElement("title");

            tooltip.textContent =
                `${rows[index].date}: ${rows[index].count}`;

            marker.appendChild(tooltip);

            svg.appendChild(marker);
        });

        container.replaceChildren(svg);
    }


    /**
     * Update accessible chart data tables.
     *
     * Use textContent instead of HTML injection.
     */
    function updateTable(selector, rows, emptyMessage) {

        const body = dashboard.querySelector(selector);

        if (!body) {
            return;
        }

        const fragment = document.createDocumentFragment();

        if (rows.length === 0) {

            const row = document.createElement("tr");

            const cell = document.createElement("td");

            cell.colSpan = 2;

            cell.textContent = emptyMessage;

            row.appendChild(cell);

            fragment.appendChild(row);

        } else {

            rows.forEach((item) => {

                const row = document.createElement("tr");

                const label = document.createElement("th");

                label.scope = "row";

                label.textContent = item.label;

                const value = document.createElement("td");

                value.textContent = String(item.count);

                row.append(label, value);

                fragment.appendChild(row);
            });
        }

        body.replaceChildren(fragment);
    }


    /**
     * Validate the report structure before updating
     * any visible statistics.
     */
    function validateReport(data) {

        const filters = data?.filters;

        const datePattern = /^\d{4}-\d{2}-\d{2}$/;

        if (
            !filters
            || !datePattern.test(filters.start_date)
            || !datePattern.test(filters.end_date)
            || typeof filters.category !== "string"
            || !Number.isInteger(filters.reporting_days)
            || filters.reporting_days < 1
            || filters.reporting_days > 366
        ) {
            return false;
        }

        const validMetrics = Array.from(
            report.querySelectorAll("[data-metric]")
        ).every((element) => {

            const value = readMetric(
                data,
                element.dataset.metric
            );

            if (element.dataset.format === "currency") {

                return typeof value === "string"
                    && /^\d+\.\d{2}$/.test(value);
            }

            if (
                element.dataset.metric ===
                "ratings.average_rating"
            ) {

                return value === null
                    || (
                        Number.isFinite(value)
                        && value >= 1
                        && value <= 5
                    );
            }

            if (element.dataset.format === "percentage") {

                return value === null
                    || (
                        Number.isFinite(value)
                        && value >= 0
                        && value <= 100
                    );
            }

            return isValidCount(value);
        });

        if (!validMetrics) {
            return false;
        }

        const distribution = data.catalogue.category_distribution;

        const popular = data.engagement.popular_services;

        const labelledRows = [distribution, popular];

        if (!labelledRows.every((rows) =>

            Array.isArray(rows)
            && rows.every((row) =>

                row
                && typeof row.label === "string"
                && isValidCount(row.count)

            )
        )) {
            return false;
        }

        const ratingRows = data.ratings.rating_distribution;

        if (
            !Array.isArray(ratingRows)
            || ratingRows.length !== 5
            || !ratingRows.every((row, index) =>

                row
                && row.score === index + 1
                && isValidCount(row.count)

            )
        ) {
            return false;
        }

        const dailySeries = [
            data.orders.daily_orders,
            data.engagement.daily_engagement,
        ];

        return dailySeries.every((rows) =>

            Array.isArray(rows)
            && rows.length === filters.reporting_days
            && rows.every((row) =>

                row
                && datePattern.test(row.date)
                && isValidCount(row.count)

            )
        );
    }


    /**
     * Render all visualizations and their data tables
     * from the same authorized JSON response.
     */
    function renderReport(data) {

        const categories =
            data.catalogue.category_distribution;

        const orders = data.orders.daily_orders;

        const engagement =
            data.engagement.daily_engagement;

        const popular =
            data.engagement.popular_services;

        const ratings =
            data.ratings.rating_distribution.map(
                (row) => ({
                    label: `${row.score}/5`,
                    count: row.count,
                })
            );

        updateMetrics(data);

        renderBarChart(
            "#category-distribution-chart",
            categories,
            "No catalogue services found."
        );

        renderTrendChart(
            "#daily-orders-chart",
            orders,
            "No active orders during this period."
        );

        renderTrendChart(
            "#daily-engagement-chart",
            engagement,
            "No recorded interactions during this period."
        );

        renderBarChart(
            "#popular-services-chart",
            popular,
            "No recorded service views."
        );

        renderBarChart(
            "#rating-distribution-chart",
            ratings,
            "No ratings were updated during this period."
        );

        updateTable(
            "#category-distribution-rows",
            categories,
            "No catalogue services found."
        );

        updateTable(
            "#daily-orders-rows",
            orders.map((row) => ({
                label: row.date,
                count: row.count,
            })),
            "No order activity."
        );

        updateTable(
            "#daily-engagement-rows",
            engagement.map((row) => ({
                label: row.date,
                count: row.count,
            })),
            "No recorded interactions."
        );

        updateTable(
            "#popular-services-rows",
            popular,
            "No recorded service views."
        );

        updateTable(
            "#rating-distribution-rows",
            ratings,
            "No ratings recorded."
        );

        // Synchronize the effective dates and category.
        FILTER_NAMES.forEach((name) => {

            form.elements.namedItem(name).value =
                data.filters[name];
        });

        dashboard.querySelector(
            "#analytics-period"
        ).textContent =
            `${data.filters.start_date} – ${data.filters.end_date}`;

        const reportingDays =
            data.filters.reporting_days;

        dashboard.querySelector(
            "#analytics-reporting-days"
        ).textContent =
            `${reportingDays} calendar ${
                reportingDays === 1 ? "day" : "days"
            }`;

        const categoryLabel = dashboard.querySelector(
            "#analytics-category"
        );

        if (categoryLabel) {

            const categoryField =
                form.elements.namedItem("category");

            categoryLabel.textContent =
                categoryField.selectedOptions[0]?.textContent
                || "All categories";
        }
    }


    /**
     * Prevent concurrent filter submissions.
     */
    function setPending(value) {

        pending = value;

        report.setAttribute(
            "aria-busy",
            String(value)
        );

        form.querySelectorAll(
            "input, select, button"
        ).forEach((element) => {

            element.disabled = value;
        });
    }


    /**
     * Retrieve analytics using validated server filters.
     *
     * Retain the previous successful report when a
     * network or validation error occurs.
     */
    async function loadReport(updateUrl = false) {

        if (pending) {
            return;
        }

        // Read values before disabling the controls.
        const parameters = new URLSearchParams();

        FILTER_NAMES.forEach((name) => {

            const field = form.elements.namedItem(name);

            parameters.set(name, field.value);
        });

        const url = new URL(
            endpoint,
            window.location.origin
        );

        if (url.origin !== window.location.origin) {

            setStatus(
                "The analytics endpoint is invalid.",
                true
            );

            return;
        }

        url.search = parameters.toString();

        const controller = new AbortController();

        setPending(true);

        setStatus("Updating analytics report…");

        const timeout = window.setTimeout(
            () => controller.abort(),
            REQUEST_TIMEOUT
        );

        try {

            const response = await fetch(url, {
                method: "GET",
                credentials: "same-origin",
                cache: "no-store",
                redirect: "manual",
                headers: {
                    Accept: "application/json",
                },
                signal: controller.signal,
            });

            // Do not continue displaying confidential
            // reports after an authorization failure.
            if (
                response.type === "opaqueredirect"
                || response.status === 401
                || response.status === 403
            ) {

                report.hidden = true;

                setStatus(
                    "Analytics access is no longer available. "
                    + "Refresh the page and sign in again.",
                    true
                );

                return;
            }

            const contentType =
                response.headers.get("Content-Type") || "";

            if (
                !contentType.includes("application/json")
            ) {

                throw new Error(
                    "Unexpected analytics response."
                );
            }

            const data = await response.json();

            if (!response.ok) {

                if (response.status === 400) {

                    const messages = Object.values(
                        data.errors || {}
                    ).flat().filter(
                        (message) => typeof message === "string"
                    );

                    setStatus(
                        (
                            messages.join(" ")
                            || "Review your reporting filters."
                        )
                        + " The previous report remains displayed.",
                        true
                    );

                } else {

                    setStatus(
                        "Analytics are temporarily unavailable. "
                        + "The previous report remains displayed.",
                        true
                    );
                }

                return;
            }

            if (!validateReport(data)) {

                throw new Error(
                    "Invalid analytics response structure."
                );
            }

            renderReport(data);

            report.hidden = false;

            // Keep the address bar consistent with
            // the successfully applied reporting filters.
            if (updateUrl) {

                const pageUrl = new URL(
                    form.action,
                    window.location.origin
                );

                FILTER_NAMES.forEach((name) => {

                    pageUrl.searchParams.set(
                        name,
                        data.filters[name]
                    );
                });

                window.history.replaceState(
                    null,
                    "",
                    pageUrl
                );
            }

            setStatus(
                updateUrl
                    ? "Analytics report updated."
                    : ""
            );

        } catch (error) {

            console.error(
                "Unable to update business analytics.",
                error
            );

            setStatus(
                (
                    error.name === "AbortError"
                        ? "The analytics request timed out."
                        : "Unable to update analytics."
                )
                + " Please try again.",
                true
            );

        } finally {

            window.clearTimeout(timeout);

            setPending(false);
        }
    }


    // Progressively enhance ordinary GET filtering.
    form.addEventListener("submit", (event) => {

        event.preventDefault();

        if (!pending) {
            loadReport(true);
        }
    });

    // Load the authorized report and initialize charts.
    loadReport();

})();