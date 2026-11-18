// Library diagnostics go to stderr so they never mix with the host application's stdout.
export function logWarn(message: string): void {
  process.stderr.write(`${message}\n`);
}
