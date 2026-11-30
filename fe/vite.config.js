import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  base: "/static/",
  envDir: "..",   // the one env file of the project: nhat/.env (only VITE_* keys reach the browser)
  plugins: [react()],
  server: { port: 5173 },
});
