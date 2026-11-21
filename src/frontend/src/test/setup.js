// Runs before every unit test file: adds DOM matchers such as toBeInTheDocument and resets the page between tests.
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => cleanup());
