import iconBlue from "src/assets/arbiter-icon-blue.jpeg";
import iconRed from "src/assets/arbiter-icon-red.jpeg";

interface BrandConfig {
  name: string;
  subtitle: string;
  logo: string;
}

const brands: Record<string, BrandConfig> = {
  arbiter: {
    name: "Arbiter",
    subtitle: "Federation Attestation Hub",
    logo: iconBlue,
  },
  "attestation-server": {
    name: "Attestation Server",
    subtitle: "RHEL Attestation Service",
    logo: iconRed,
  },
};

const brandKey = import.meta.env.VITE_APP_BRAND || "arbiter";

export const brand: BrandConfig = brands[brandKey] ?? brands.arbiter;
