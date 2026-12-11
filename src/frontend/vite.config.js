import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server runs on port 3000
export default defineConfig({
  plugins: [react()],
  server: { host: true, port: 3000 },
  // unit tests (`npm test`): components in a simulated browser; e2e/ is Playwright's (`npm run test:e2e`)
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.js"],
    include: ["src/**/*.test.{js,jsx}"],
  },
});
