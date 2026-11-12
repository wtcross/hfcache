/** Test-only built controls importing production job and schedule adapters. */
import { useEffect, useState, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ApiClient } from "../../src/api/client";
import { createApiScope } from "../../src/api/identity";
import { createDurableJobObserver } from "../../src/state/durable-job-observation";
import {
    createReadCoordinator,
    createRetentionBudget,
} from "../../src/state/retention-budget";

const suffix = "/__job_recovery__/index.html";
if (!location.pathname.endsWith(suffix))
    throw new Error("Owned fixture route required");
const prefix = location.pathname.slice(0, -suffix.length);
const scope = createApiScope({
    origin: location.origin,
    publicPrefix: prefix,
    archiveId: new URL(location.href).searchParams.get("archive"),
    authorityEpoch: "owned-recovery",
    subject: "owned-basic-administrator",
    credentialClass: "rest-writer",
    instanceId: null,
    configFingerprint: null,
});
const client = new ApiClient({ scope, authenticationMethod: "basic" });
const retention = createRetentionBudget(),
    reads = createReadCoordinator();
const observer = createDurableJobObserver({
    retention,
    reads,
    pollMilliseconds: 100,
    retryMilliseconds: 50,
    sessionMilliseconds: 60000,
});
const SCHEDULE = "4".repeat(32);
const importedScheduleId = new URL(location.href).searchParams.get("imported");
const definition = {
    schema_version: 1 as const,
    command: "sync" as const,
    request: {
        schema_version: 1 as const,
        namespace: "jobs-v1" as const,
        selectors: [],
    },
    calendar: {
        cadence: "daily" as const,
        local_time: "04:20",
        weekdays: [],
        timezone: "Etc/UTC",
        gap_policy: "skip" as const,
        fold_policy: "first" as const,
        misfire_policy: "skip" as const,
    },
    enabled: false,
    paused: true,
};
// eslint-disable-next-line react-refresh/only-export-components -- isolated built fixture root
function App() {
    const state = useSyncExternalStore(observer.subscribe, observer.snapshot);
    const [current, setCurrent] = useState<string | null>(null);
    const [jobs, setJobs] = useState<Readonly<Record<string, string>>>({});
    const [read, setRead] = useState<unknown>(null);
    const [fault, setFault] = useState<string | null>(null);
    async function admit(name: string) {
        const result = await client.submitDurableSync(
            { schema_version: 1, namespace: "jobs-v1", selectors: [] },
            { idempotencyKey: "owned-browser-" + name },
        );
        setRead(result);
        if (result.kind !== "accepted")
            throw new Error("Owned admission failed");
        const id = result.payload.job.job_id;
        setJobs((old) => ({ ...old, [name]: id }));
        setCurrent(id);
    }
    async function cancel() {
        if (current === null) throw new Error("Owned current job required");
        const result = await client.cancelJob(current, {
            idempotencyKey: "owned-cancel-" + current,
        });
        setRead(result);
        if (result.kind !== "accepted")
            throw new Error("Owned cancellation failed");
    }
    async function retry() {
        const source = jobs.failed;
        if (source === undefined)
            throw new Error("Owned failed source required");
        const result = await client.retryFailedJob(source, {
            idempotencyKey: "owned-linked-retry",
        });
        setRead(result);
        if (result.kind !== "accepted")
            throw new Error("Owned retry admission failed");
        const id = result.payload.job.job_id;
        setJobs((old) => ({ ...old, retry: id }));
        setCurrent(id);
    }
    async function discover() {
        const result = await client.listJobs();
        if (result.kind !== "success" || result.payload.jobs[0] === undefined)
            throw new Error("Owned discovery failed");
        setRead(result);
        setCurrent(result.payload.jobs[0].job_id);
    }
    async function detail() {
        if (current === null) throw new Error("Owned current job required");
        setRead(await client.readJob(current));
    }
    async function attemptOriginal() {
        if (state.progress === null || state.outcome === null)
            throw new Error("Owned observed outcome required");
        const detail = await client.readJob(state.progress.job.job_id);
        if (detail.kind !== "success")
            throw new Error("Owned frozen detail required");
        const attempt = state.outcome.attempts.find(
            (item) => item.original_result_digest !== null,
        );
        if (attempt === undefined)
            throw new Error("Owned original attempt required");
        setRead(
            await client.readJobAttemptResult(
                state.progress,
                detail.payload,
                state.outcome,
                attempt.attempt_id,
            ),
        );
    }
    function run(action: () => Promise<unknown>) {
        setFault(null);
        void action().catch(() => {
            setFault("Owned action failed; inspect retained response");
        });
    }
    useEffect(() => {
        const visibility = () => {
            observer.setHidden(document.hidden);
        };
        const online = () => {
            observer.setOffline(!navigator.onLine);
        };
        document.addEventListener("visibilitychange", visibility);
        window.addEventListener("offline", online);
        window.addEventListener("online", online);
        return () => {
            document.removeEventListener("visibilitychange", visibility);
            window.removeEventListener("offline", online);
            window.removeEventListener("online", online);
            observer.dispose();
        };
    }, []);
    return (
        <main>
            <h1>Owned database recovery adapters</h1>
            {(["queued", "failed", "held"] as const).map((name) => (
                <button
                    key={name}
                    onClick={() => {
                        run(() => admit(name));
                    }}
                >
                    Admit {name}
                </button>
            ))}
            <button
                onClick={() => {
                    run(cancel);
                }}
            >
                Cancel current
            </button>
            <button
                onClick={() => {
                    run(retry);
                }}
            >
                Retry failed
            </button>
            <button
                onClick={() => {
                    run(discover);
                }}
            >
                Discover jobs
            </button>
            <button
                onClick={() => {
                    run(detail);
                }}
            >
                Read frozen detail
            </button>
            <button
                disabled={current === null}
                onClick={() => {
                    if (current !== null)
                        void observer.observe(current, client, 1);
                }}
            >
                Observe current
            </button>
            <button
                onClick={() => {
                    observer.pause();
                }}
            >
                Pause observation
            </button>
            <button
                onClick={() => {
                    run(attemptOriginal);
                }}
            >
                Read attempt original
            </button>
            <button
                onClick={() => {
                    run(async () => {
                        setRead(
                            await client.saveSchedule(SCHEDULE, {
                                schema_version: 1,
                                expected_version: 0,
                                definition,
                            }),
                        );
                    });
                }}
            >
                Create disabled schedule
            </button>
            <button
                onClick={() => {
                    run(async () => {
                        setRead(await client.readSchedules());
                    });
                }}
            >
                List schedules
            </button>
            <button
                onClick={() => {
                    run(async () => {
                        if (importedScheduleId === null)
                            throw new Error("Owned imported ID required");
                        setRead(await client.readSchedule(importedScheduleId));
                    });
                }}
            >
                Read imported schedule
            </button>
            <button
                onClick={() => {
                    run(async () => {
                        if (importedScheduleId === null)
                            throw new Error("Owned imported ID required");
                        setRead(
                            await client.readScheduleDecisions(
                                importedScheduleId,
                            ),
                        );
                    });
                }}
            >
                Read imported decisions
            </button>
            <button
                onClick={() => {
                    run(async () => {
                        setRead(
                            await client.saveSchedule(SCHEDULE, {
                                schema_version: 1,
                                expected_version: 1,
                                definition: { ...definition, paused: false },
                            }),
                        );
                    });
                }}
            >
                Edit disabled schedule
            </button>
            <button
                onClick={() => {
                    run(async () => {
                        setRead(await client.readSchedule(SCHEDULE));
                    });
                }}
            >
                Read schedule
            </button>
            <button
                onClick={() => {
                    run(async () => {
                        setRead(await client.readScheduleDecisions(SCHEDULE));
                    });
                }}
            >
                Read decisions
            </button>
            <button
                onClick={() => {
                    run(async () => {
                        setRead(await client.deleteSchedule(SCHEDULE, 2));
                    });
                }}
            >
                Delete schedule
            </button>
            <button
                onClick={() => {
                    observer.dispose();
                    setCurrent(null);
                    setRead(null);
                    setJobs({});
                }}
            >
                Dispose observer
            </button>
            <output data-testid="current">{current ?? "none"}</output>
            <output data-testid="phase">{state.phase}</output>
            <output data-testid="mode">{state.mode}</output>
            <output data-testid="fault">{fault ?? "none"}</output>
            <pre data-testid="jobs">{JSON.stringify(jobs)}</pre>
            <pre data-testid="read">{JSON.stringify(read)}</pre>
            <pre data-testid="observation">{JSON.stringify(state)}</pre>
            <output data-testid="retained">{retention.usedBytes}</output>
        </main>
    );
}
const element = document.getElementById("root");
if (element === null) throw new Error("Fixture root missing");
createRoot(element).render(<App />);
