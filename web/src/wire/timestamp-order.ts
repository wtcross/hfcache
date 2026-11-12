/** Shared exact UTC/microsecond ordering without semantic-registry imports. */
import { WireError } from "./json";

function check(value: boolean): void {
    if (!value) throw new WireError("semantic");
}
function text(value: unknown): string {
    if (typeof value !== "string") throw new WireError("semantic");
    return value;
}

export function timestampParts(
    value: unknown,
    serialized = false,
): readonly number[] {
    const source = text(value);
    const match =
        /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?Z$/u.exec(
            source,
        );
    if (match === null || match[0] !== source) throw new WireError("semantic");
    const year = Number(match[1]),
        month = Number(match[2]),
        day = Number(match[3]);
    const hour = Number(match[4]),
        minute = Number(match[5]),
        second = Number(match[6]);
    const fraction = match[7] ?? "";
    const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
    const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][
        month - 1
    ];
    check(
        year >= 1 &&
            year <= 9999 &&
            days !== undefined &&
            day >= 1 &&
            day <= days &&
            hour < 24 &&
            minute < 60 &&
            second < 60 &&
            (!serialized || fraction.length === 6),
    );
    return [
        year,
        month,
        day,
        hour,
        minute,
        second,
        Number(fraction.padEnd(6, "0")),
    ];
}

export function compareTimestamps(left: unknown, right: unknown): number {
    const a = timestampParts(left),
        b = timestampParts(right);
    for (let index = 0; index < a.length; index++) {
        const x = a[index],
            y = b[index];
        if (x !== undefined && y !== undefined && x !== y)
            return x < y ? -1 : 1;
    }
    return 0;
}
