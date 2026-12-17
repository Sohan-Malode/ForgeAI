export const formatGB = (bytes?: number) => (bytes ? `${(bytes / 1e9).toFixed(1)} GB` : "—");
/** Last segment of a Windows or POSIX path. */
export const baseName = (p: string) => p.split(/[\\/]/).filter(Boolean).pop() ?? p;
