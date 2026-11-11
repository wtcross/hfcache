import { fireEvent, render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { IndexedObservation } from "../src/components/IndexedObservation";
import { decodeReadObservation } from "../src/wire/generated";
import { parseWireJson } from "../src/wire/json";

const observation = decodeReadObservation(
    parseWireJson(
        JSON.stringify({
            controller_id: "12345678-1234-1234-1234-123456789abc",
            archive_id: "01234567-89ab-cdef-0123-456789abcdef",
            target_id: "default",
            catalog_generation: 7,
            policy_fingerprint: "a".repeat(64),
            curation_fingerprint: "b".repeat(64),
            state: "stale",
            coverage: "incomplete",
            last_complete_reconciliation: "2026-11-10T12:00:00.000001Z",
            observed_at: {
                inventory: "2026-11-10T12:00:00.000001Z",
                metadata: null,
                reports: null,
                health: null,
                policy: "2026-11-10T12:00:00.000001Z",
            },
        }),
    ),
);

test("stale and incomplete observations expose age before optional provenance", () => {
    render(<IndexedObservation observation={observation} />);
    expect(screen.getByRole("status")).toHaveTextContent("Stale indexed data.");
    expect(screen.getByRole("status")).toHaveTextContent(
        "2026-11-10T12:00:00.000001Z",
    );
    expect(screen.getByText("Some metadata is incomplete.")).toBeVisible();
    const summary = screen.getByText("Observation details");
    expect(summary.closest("details")).not.toHaveAttribute("open");
    expect(screen.getByText(observation.controller_id)).not.toBeVisible();
    fireEvent.click(summary);
    expect(screen.getByText(observation.controller_id)).toBeVisible();
    expect(screen.getAllByText("Unobserved")).toHaveLength(3);
});

test.each([
    ["initializing", "Index is starting."],
    ["unavailable", "Indexed data is unavailable."],
] as const)(
    "%s has an explicit state without an empty archive claim",
    (availability, text) => {
        render(
            <IndexedObservation
                observation={null}
                availability={availability}
            />,
        );
        expect(screen.getByRole("status")).toHaveTextContent(text);
        expect(screen.queryByText("Observation details")).toBeNull();
    },
);

test("an explicit legacy profile adds no indexed observation display", () => {
    const { container } = render(<IndexedObservation observation={null} />);
    expect(container).toBeEmptyDOMElement();
});

test("a failed follow-up keeps prior age and coverage with the latest unavailable status", () => {
    render(
        <IndexedObservation
            observation={{ ...observation, state: "current_as_observed" }}
            availability="unavailable"
        />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(
        "Indexed data is unavailable.",
    );
    expect(screen.getByRole("status")).toHaveTextContent(
        "2026-11-10T12:00:00.000001Z",
    );
    expect(screen.getByText("Some metadata is incomplete.")).toBeVisible();
    expect(screen.getByText("Observation details")).toBeVisible();
});
