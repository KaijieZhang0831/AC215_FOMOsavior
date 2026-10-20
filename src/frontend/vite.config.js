import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server runs on port 3000
export default defineConfig({
  plugins: [react()],
  server: { host: true, port: 3000 },
});
