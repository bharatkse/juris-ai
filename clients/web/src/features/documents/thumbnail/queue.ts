export function createTaskQueue(limit: number) {
  const capacity = Math.max(1, limit);
  let active = 0;
  const waiting: Array<() => void> = [];

  function pump() {
    while (active < capacity && waiting.length > 0) {
      const start = waiting.shift();
      start?.();
    }
  }

  return {
    get active() {
      return active;
    },
    get pending() {
      return waiting.length;
    },
    run<T>(task: () => Promise<T>): Promise<T> {
      return new Promise<T>((resolve, reject) => {
        waiting.push(() => {
          active += 1;
          task()
            .then(resolve, reject)
            .finally(() => {
              active -= 1;
              pump();
            });
        });
        pump();
      });
    },
  };
}
