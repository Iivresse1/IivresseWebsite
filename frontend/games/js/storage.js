"use strict";

(function (root) {
  const STORAGE_KEYS = {
    gomoku: "livresse.leisure.gomoku.state.v1",
    "2048": "livresse.leisure.2048.state.v1",
    "2048best": "livresse.leisure.2048.best",
    profile: "livresse.leisure.profile.v1",
  };

  function read(key, fallback = null) {
    try {
      const raw = root.localStorage?.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch {
      return fallback;
    }
  }

  function write(key, value) {
    try {
      root.localStorage?.setItem(key, JSON.stringify(value));
    } catch {
      // Local storage is optional; the game still works for the current session.
    }
  }

  function remove(key) {
    try {
      root.localStorage?.removeItem(key);
    } catch {
      // Ignore unavailable private storage.
    }
  }

  root.GameStorage = { STORAGE_KEYS, read, write, remove };
})(window);
