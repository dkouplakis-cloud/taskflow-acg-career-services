
"use strict";

/**
 * TaskFlow | ACG Career Services
 * Administrator business analytics.
 *
 * Progressively enhance server-rendered reports using
 * the protected JSON endpoint and local Chart.js charts.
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

    const chartSpecifications = new Map();

    const REQUEST_TIMEOUT = 15000;

    const FILTER_NAMES = [
        "start_date",
        "end_date",
        "category",
    ];

    let pending = false;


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
     * Format numerical chart values as simulated euro amounts.
     */
    function formatCurrency(value) {

        return new Intl.NumberFormat("en-IE", {
            style: "currency",
            currency: "EUR",
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
        }).format(value);
    }

    /**
     * Read chart colours from the current application theme.
     */
    function getChartPalette() {

        const styles = window.getComputedStyle(dashboard);

        return {
            primary: styles.getPropertyValue(
                "--ba-chart-primary"
            ).trim(),

            secondary: styles.getPropertyValue(
                "--ba-chart-secondary"
            ).trim(),

            text: styles.getPropertyValue(
                "--ba-text"
            ).trim(),

            muted: styles.getPropertyValue(
                "--ba-muted"
            ).trim(),

            grid: styles.getPropertyValue(
                "--ba-chart-grid"
            ).trim(),

            surface: styles.getPropertyValue(
                "--ba-surface"
            ).trim(),
        };
    }


    /**
     * Destroy an existing chart before replacing its canvas.
     */
    function destroyChart(container) {

        const canvas = container.querySelector("canvas");

        if (canvas && window.Chart) {
            window.Chart.getChart(canvas)?.destroy();
        }
    }


    /**
     * Render a responsive Chart.js visualization.
     *
     * Accessible HTML tables remain the authoritative
     * numerical alternative to the visual presentation.
     */
    function renderChart(
        selector,
        rows,
        emptyMessage,
        type,
        format = "count"
    ) {

        const container = dashboard.querySelector(selector);

        if (!container) {
            return;
        }

        chartSpecifications.set(selector, {
            rows,
            emptyMessage,
            type,
            format,
        });

        destroyChart(container);

        if (
            rows.length === 0
            || !rows.some((row) => row.count > 0)
        ) {
            renderEmptyChart(container, emptyMessage);
            return;
        }

        // Preserve the numerical report if Chart.js
        // is unavailable or fails to initialize.
        if (typeof window.Chart !== "function") {

            renderEmptyChart(
                container,
                "Chart unavailable. See the data table."
            );

            return;
        }

        const palette = getChartPalette();

        const isTrend = type === "line";

        const frame = document.createElement("div");

        frame.className = "ba-chart-frame";

        if (!isTrend && rows.length > 5) {
            frame.classList.add("ba-chart-frame-tall");
        }

        const canvas = document.createElement("canvas");

        // The accompanying table provides the accessible
        // equivalent of the canvas visualization.
        canvas.setAttribute("aria-hidden", "true");

        frame.appendChild(canvas);

        container.replaceChildren(frame);

        const labels = rows.map(
            (row) => isTrend ? row.date : row.label
        );

        const values = rows.map(
            (row) => row.count
        );

        const categoryScale = {
            grid: {
                display: false,
            },

            ticks: {
                color: palette.muted,
                autoSkip: isTrend,
                maxRotation: 0,

                callback(value) {

                    const label = String(
                        this.getLabelForValue(value)
                    );

                    if (isTrend) {
                        return label.slice(5);
                    }

                    // Keep long service names from
                    // consuming the entire plotting area.
                    return label.length > 24
                        ? `${label.slice(0, 23)}…`
                        : label;
                },
            },
        };

        if (isTrend) {
            categoryScale.ticks.maxTicksLimit = 6;
        }

        const valueScale = {
            beginAtZero: true,

            grid: {
                color: palette.grid,
            },

            ticks: {
                color: palette.muted,
                precision: 0,
            },
        };

        if (format === "currency") {

            // Monetary axes must support fractional values.
            delete valueScale.ticks.precision;

            valueScale.ticks.callback = (value) => (
                formatCurrency(value)
            );
        }

                if (format === "rating") {

            // All service ratings use the same
            // five-point scale for fair comparisons.
            valueScale.min = 0;
            valueScale.max = 5;
            valueScale.ticks.stepSize = 1;
        }

        const dataset = {
            data: values,

            borderColor: palette.primary,

            backgroundColor: isTrend
                ? palette.primary
                : values.map(
                    (_, index) => index % 2 === 0
                        ? palette.primary
                        : palette.secondary
                ),

            borderWidth: isTrend ? 2 : 0,
        };

        if (isTrend) {

            Object.assign(dataset, {
                tension: 0,
                fill: false,
                pointRadius: rows.length > 60 ? 0 : 3,
                pointHoverRadius: 5,
            });

        } else {

            Object.assign(dataset, {
                borderRadius: 5,
                maxBarThickness: 26,
            });
        }

        try {

            new window.Chart(canvas, {
                type,

                data: {
                    labels,
                    datasets: [dataset],
                },

                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: false,

                    indexAxis: isTrend ? "x" : "y",

                    color: palette.text,

                    interaction: {
                        mode: "nearest",
                        intersect: false,
                    },

                    plugins: {
                        legend: {
                            display: false,
                        },

                        tooltip: {
                            backgroundColor: palette.surface,
                            titleColor: palette.text,
                            bodyColor: palette.text,
                            borderColor: palette.grid,
                            borderWidth: 1,
                            padding: 12,
                            displayColors: false,

                            callbacks: {
                                label(context) {

                                    if (format === "currency") {
                                        return formatCurrency(
                                            context.raw
                                        );
                                    }

                                    if (format === "rating") {
                                        return (
                                            Number(context.raw)
                                                .toFixed(2)
                                            + " / 5"
                                        );
                                    }

                                    return String(context.raw);
                                },
                            },
                        },
                    },

                    scales: isTrend
                        ? {
                            x: categoryScale,
                            y: valueScale,
                        }
                        : {
                            x: valueScale,
                            y: categoryScale,
                        },
                },
            });

        } catch (error) {

            destroyChart(container);

            renderEmptyChart(
                container,
                "Chart unavailable. See the data table."
            );

            console.error(
                "Unable to initialize analytics chart.",
                error
            );
        }
    }


    /**
     * Render a horizontal count or rating distribution.
     */
    function renderBarChart(
        selector,
        rows,
        emptyMessage,
        format = "count"
    ) {

        renderChart(
            selector,
            rows,
            emptyMessage,
            "bar",
            format
        );
    }


    /**
     * Render a daily activity or monetary trend.
     */
    function renderTrendChart(
        selector,
        rows,
        emptyMessage,
        format = "count"
    ) {

        renderChart(
            selector,
            rows,
            emptyMessage,
            "line",
            format
        );
    }


    /**
     * Update accessible report tables safely.
     *
     * The first column identifies the row. Additional
     * numerical columns are selected by valueKeys.
     * Text is inserted without HTML interpretation.
     */
    function updateTable(
        selector,
        rows,
        emptyMessage,
        valueKeys = ["count"]
    ) {

        const body = dashboard.querySelector(selector);

        if (!body) {
            return;
        }

        const fragment = document.createDocumentFragment();

        if (rows.length === 0) {

            const row = document.createElement("tr");

            const cell = document.createElement("td");

            cell.colSpan = valueKeys.length + 1;

            cell.textContent = emptyMessage;

            row.appendChild(cell);

            fragment.appendChild(row);

        } else {

            rows.forEach((item) => {

                const row = document.createElement("tr");

                const label = document.createElement("th");

                label.scope = "row";

                label.textContent = item.label;

                row.appendChild(label);

                valueKeys.forEach((key) => {

                    const value = document.createElement("td");

                    value.textContent = String(item[key]);

                    row.appendChild(value);
                });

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

        const labelledRows = [
            distribution,
            popular,
            data.orders.best_selling_items,
            data.engagement.most_viewed_categories,
        ];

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

        // Validate the top-rated service ranking before
        // rendering any statistics or visualizations.
        const highestRated = data.ratings.highest_rated_items;

        if (
            !Array.isArray(highestRated)
            || highestRated.length > 5
            || !highestRated.every((row) =>

                row
                && typeof row.label === "string"
                && Number.isFinite(row.average_rating)
                && row.average_rating >= 1
                && row.average_rating <= 5
                && isValidCount(row.rating_count)
                && row.rating_count > 0

            )
        ) {
            return false;
        }

        // Validate catalogue performance opportunities.
        const opportunities = data.underperforming;

        if (!opportunities) {
            return false;
        }

        const opportunityGroups = [
            [
                opportunities.no_view_count,
                opportunities.no_view_items,
            ],
            [
                opportunities.no_sale_count,
                opportunities.no_sale_items,
            ],
        ];

        const validOpportunities = opportunityGroups.every(
            ([count, rows]) =>

                isValidCount(count)
                && Array.isArray(rows)
                && rows.length === count
                && rows.every((row) =>

                    row
                    && Number.isSafeInteger(row.item_id)
                    && row.item_id > 0
                    && typeof row.label === "string"
                    && row.label.trim().length > 0

                )
                && new Set(
                    rows.map((row) => row.item_id)
                ).size === rows.length
        );

        if (!validOpportunities) {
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

        // Verify the prescribed top-five order ranking.
        if (
            data.orders.best_selling_items.length > 5
            || !data.orders.best_selling_items.every(
                (row) => row.count > 0
            )
        ) {
            return false;
        }

        // Revenue values remain decimal strings in the
        // JSON response to preserve monetary precision.
        const revenueRows = data.orders.daily_revenue;

        if (
            !Array.isArray(revenueRows)
            || revenueRows.length !== filters.reporting_days
            || !revenueRows.every((row, index) =>

                row
                && typeof row.date === "string"
                && datePattern.test(row.date)
                && row.date ===
                    data.orders.daily_orders?.[index]?.date
                && typeof row.amount === "string"
                && /^\d+\.\d{2}$/.test(row.amount)
                && Number.isFinite(Number(row.amount))

            )
        ) {
            return false;
        }

        // Validate account registration statistics.
        const registrations = data.registrations;

        if (
            !registrations
            || !isValidCount(
                registrations.total_registrations
            )
            || !Array.isArray(
                registrations.daily_registrations
            )
            || registrations.daily_registrations.length
                !== filters.reporting_days
            || !registrations.daily_registrations.every(
                (row, index) =>

                    row
                    && typeof row.date === "string"
                    && datePattern.test(row.date)
                    && row.date ===
                        data.orders.daily_orders?.[index]?.date
                    && isValidCount(row.count)

            )
        ) {
            return false;
        }

        const registrationTotal =
            registrations.daily_registrations.reduce(
                (total, row) => total + row.count,
                0
            );

        if (
            !isValidCount(registrationTotal)
            || registrationTotal
                !== registrations.total_registrations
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

        const revenue = data.orders.daily_revenue;

        const bestSelling = data.orders.best_selling_items;

        const engagement =
            data.engagement.daily_engagement;

        const popular =
            data.engagement.popular_services;

        const viewedCategories =
            data.engagement.most_viewed_categories;

        const highestRated =
            data.ratings.highest_rated_items;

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
            "#daily-revenue-chart",
            revenue.map((row) => ({
                date: row.date,
                count: Number(row.amount),
            })),
            "No simulated revenue during this period.",
            "currency"
        );

        renderBarChart(
            "#best-selling-items-chart",
            bestSelling,
            "No qualifying orders during this period."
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
            "#most-viewed-categories-chart",
            viewedCategories.slice(0, 10),
            "No recorded category views."
        );

        renderBarChart(
            "#rating-distribution-chart",
            ratings,
            "No ratings were updated during this period."
        );

        renderBarChart(
            "#highest-rated-items-chart",
            highestRated.map((row) => ({
                label: row.label,
                count: row.average_rating,
            })),
            "No rated services during this period.",
            "rating"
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
            "#daily-revenue-rows",
            revenue.map((row) => ({
                label: row.date,
                count: `€${row.amount}`,
            })),
            "No revenue data."
        );

        updateTable(
            "#best-selling-items-rows",
            bestSelling,
            "No qualifying orders."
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

        updateTable(
            "#most-viewed-categories-rows",
            viewedCategories,
            "No recorded category views."
        );

        updateTable(
            "#highest-rated-items-rows",
            highestRated.map((row) => ({
                label: row.label,
                average: (
                    row.average_rating.toFixed(2)
                    + "/5"
                ),
                ratingCount: row.rating_count,
            })),
            "No rated services during this period.",
            ["average", "ratingCount"]
        );

        updateTable(
            "#no-view-items-rows",
            data.underperforming.no_view_items,
            "No services without views were identified.",
            []
        );

        updateTable(
            "#no-sale-items-rows",
            data.underperforming.no_sale_items,
            "No services without sales were identified.",
            []
        );

        const dailyRegistrations =
            data.registrations.daily_registrations;

        renderTrendChart(
            "#daily-registrations-chart",
            dailyRegistrations,
            "No new user accounts during this period."
        );

        updateTable(
            "#daily-registrations-rows",
            dailyRegistrations.map((row) => ({
                label: row.date,
                count: row.count,
            })),
            "No registration data."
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


    // Canvas colours must be refreshed when the
    // application changes between light and dark themes.
    const themeObserver = new MutationObserver(() => {

        if (report.hidden) {
            return;
        }

        chartSpecifications.forEach(
            (specification, selector) => {

                renderChart(
                    selector,
                    specification.rows,
                    specification.emptyMessage,
                    specification.type,
                    specification.format
                );
            }
        );
    });

    themeObserver.observe(
        document.documentElement,
        {
            attributes: true,
            attributeFilter: ["data-theme"],
        }
    );

    themeObserver.observe(
        document.body,
        {
            attributes: true,
            attributeFilter: ["data-theme"],
        }
    );

    // Load the authorized report and initialize charts.
    loadReport();

})();