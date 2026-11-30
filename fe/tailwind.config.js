import defaultTheme from "tailwindcss/defaultTheme";

/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  theme: {
    extend: {
      fontFamily: { sans: ['"Be Vietnam Pro"', ...defaultTheme.fontFamily.sans] },
      colors: {
        // logo colours: seal red and gold; DEFAULT red is a shade darker than the logo for text contrast on white
        son: { DEFAULT: "#C62828", dark: "#A11D1D", soft: "#FDEEEE" },
        vang: { DEFAULT: "#F4B400", dark: "#D49B00", soft: "#FFF7DD" },
        sea: { DEFAULT: "#0F3D52", deep: "#0A2C3C", light: "#2F6F8A" }, // East Sea, behind the map
        brand: {
          50: "#F0F6FC",
          100: "#E0ECF8",
          500: "#255C8C",
          600: "#1D4A72",
          700: "#163857",
        },
      },
      keyframes: {
        wall: { to: { transform: "translateY(-30%)" } },
        popin: { from: { opacity: "0", transform: "scale(.97)" }, to: { opacity: "1", transform: "none" } },
      },
      animation: { wall: "wall 90s ease-in-out infinite alternate" },
    },
  },
  plugins: [],
};
