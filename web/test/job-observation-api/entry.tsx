/** Test-only built view importing the production read client and observer. */
import { useEffect, useState, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { ApiClient } from "../../src/api/client";
import type { DurableJobCursor } from "../../src/api/client";
import { createApiScope } from "../../src/api/identity";
import { createDurableJobObserver } from "../../src/state/durable-job-observation";
import {
    createRetentionBudget,
    createReadCoordinator,
} from "../../src/state/retention-budget";
const suffix = "/__job_observer__/index.html";
if (!location.pathname.endsWith(suffix))
    throw new Error("Owned fixture route required");
const prefix = location.pathname.slice(0, -suffix.length);
const archive = new URL(location.href).searchParams.get("archive");
const scope = createApiScope({
    origin: location.origin,
    publicPrefix: prefix,
    archiveId: archive,
    authorityEpoch: "owned-observer",
    subject: "owned-basic-administrator",
    credentialClass: "rest-writer",
    instanceId: null,
    configFingerprint: null,
});
const client = new ApiClient({ scope });
const retention = createRetentionBudget(),
    reads = createReadCoordinator();
const observerOptions = {
    retention,
    reads,
    pollMilliseconds: 100,
    retryMilliseconds: 50,
    sessionMilliseconds: 60000,
};
const observer = createDurableJobObserver(observerOptions);
const eofObserver = createDurableJobObserver(observerOptions);
// eslint-disable-next-line react-refresh/only-export-components -- isolated built fixture root
function App() {
    const state = useSyncExternalStore(observer.subscribe, observer.snapshot);
    const eofState = useSyncExternalStore(
        eofObserver.subscribe,
        eofObserver.snapshot,
    );
    const [job, setJob] = useState<string | null>(null),
        [discovery, setDiscovery] = useState("not loaded"),
        [saved, setSaved] = useState<DurableJobCursor | undefined>(),
        [eofCursor, setEofCursor] = useState<DurableJobCursor | undefined>();
    async function discover() {
        const listing = await client.listJobs();
        if (listing.kind !== "success") throw new Error("Job discovery failed");
        const first = listing.payload.jobs[0];
        if (first === undefined) throw new Error("Owned job missing");
        const detail = await client.readJob(first.job_id);
        if (detail.kind !== "success") throw new Error("Job detail failed");
        setJob(first.job_id);
        setDiscovery(detail.payload.job.job_id);
    }
    function follow() {
        if (job !== null) void observer.observe(job, client, 1, saved);
    }
    function pause() {
        observer.pause();
    }
    useEffect(() => {
        const visibility = () => {
                observer.setHidden(document.hidden);
                eofObserver.setHidden(document.hidden);
            },
            online = () => {
                observer.setOffline(!navigator.onLine);
                eofObserver.setOffline(!navigator.onLine);
            };
        document.addEventListener("visibilitychange", visibility);
        window.addEventListener("offline", online);
        window.addEventListener("online", online);
        return () => {
            document.removeEventListener("visibilitychange", visibility);
            window.removeEventListener("offline", online);
            window.removeEventListener("online", online);
            observer.dispose();
            eofObserver.dispose();
        };
    }, []);
    return (
        <main>
            <h1>Owned durable job observation</h1>
            <button
                onClick={() => {
                    void discover();
                }}
            >
                Discover job
            </button>
            <output data-testid="discovery">{discovery}</output>
            <button disabled={job === null} onClick={follow}>
                Observe job
            </button>
            <button
                onClick={() => {
                    setSaved(state.cursor ?? undefined);
                }}
            >
                Save replay cursor
            </button>
            <button
                disabled={state.cursor === null}
                onClick={() => {
                    if (state.cursor !== null)
                        setSaved({
                            ...state.cursor,
                            executionId: "0".repeat(32),
                        });
                }}
            >
                Replay prior execution
            </button>
            <button onClick={pause}>Pause observation</button>
            <output data-testid="phase">{state.phase}</output>
            <output data-testid="mode">{state.mode}</output>
            <output data-testid="resync">{state.resync ?? "none"}</output>
            <pre data-testid="observation">{JSON.stringify(state)}</pre>
            <button
                disabled={
                    job === null ||
                    state.progress?.execution_id === null ||
                    state.progress === null
                }
                onClick={() => {
                    const execution = state.progress?.execution_id;
                    if (
                        job !== null &&
                        execution !== null &&
                        execution !== undefined
                    )
                        setEofCursor({
                            jobId: job,
                            executionId: execution,
                            sequence: 0,
                        });
                }}
            >
                Select EOF replay from start
            </button>
            <button
                disabled={job === null || eofCursor === undefined}
                onClick={() => {
                    if (job !== null && eofCursor !== undefined)
                        void eofObserver.observe(job, client, 1, eofCursor);
                }}
            >
                Observe EOF job
            </button>
            <output data-testid="eof-phase">{eofState.phase}</output>
            <output data-testid="eof-mode">{eofState.mode}</output>
            <pre data-testid="eof-observation">{JSON.stringify(eofState)}</pre>
            <output data-testid="retained">{retention.usedBytes}</output>
        </main>
    );
}
const element = document.getElementById("root");
if (element === null) throw new Error("Fixture root missing");
createRoot(element).render(<App />);
