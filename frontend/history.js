"use strict";

// История и файлы хранятся локально в IndexedDB.
const reviewHistory = (() => {
  const limit = 5;
  let connection;

  function open() {
    if (!connection) {
      connection = new Promise((resolve, reject) => {
        const request = indexedDB.open("python-review-history", 1);
        request.onupgradeneeded = () => request.result.createObjectStore("files", {
          keyPath: "id", autoIncrement: true,
        });
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
    }
    return connection;
  }

  async function transaction(mode, run) {
    // Результат доступен после подтверждения всей транзакции.
    const db = await open();
    return new Promise((resolve, reject) => {
      const change = db.transaction("files", mode);
      const value = run(change.objectStore("files"));
      change.oncomplete = () => resolve(value);
      change.onabort = () => reject(change.error);
    });
  }

  return {
    async recent() {
      // Обратный курсор начинается с самой новой записи.
      const entries = [];
      await transaction("readonly", (files) => {
        files.openCursor(null, "prev").onsuccess = ({ target }) => {
          const cursor = target.result;
          if (!cursor) return;
          entries.push(cursor.value);
          if (entries.length < limit) cursor.continue();
        };
      });
      return entries;
    },
    save(entry) {
      // Сохранение и удаление старых записей выполняются атомарно.
      return transaction("readwrite", (files) => {
        files.add(entry);
        let seen = 0;
        files.openCursor(null, "prev").onsuccess = ({ target }) => {
          const cursor = target.result;
          if (!cursor) return;
          if (++seen > limit) cursor.delete();
          cursor.continue();
        };
      });
    },
    clear() {
      return transaction("readwrite", (files) => { files.clear(); });
    },
  };
})();
