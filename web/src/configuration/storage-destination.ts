import type { StorageTargetsView, StorageTargetView } from "../wire/generated";

/** The adopted original is a Library destination before its protected binding is set. */
export function eligibleDestinations(
    registry: StorageTargetsView | null,
): readonly StorageTargetView[] {
    if (registry === null) return [];
    return registry.targets.filter(
        (target) =>
            target.desired_state === "enabled" &&
            (target.original ||
                registry.approved_bindings.some(
                    (binding) =>
                        binding.binding_id === target.binding?.binding_id &&
                        binding.server === target.binding.server &&
                        binding.export === target.binding.export,
                )),
    );
}
