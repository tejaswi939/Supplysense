import { configure } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
import { setAccessToken } from "../lib/api";

afterEach(() => {
  cleanup();
  setAccessToken(null);
});

configure({ asyncUtilTimeout: 4000 }); // the first test of a file also loads the app, which takes over a second on a busy computer
