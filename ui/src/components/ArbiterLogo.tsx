import React from "react";
import { brand } from "src/branding";

interface ArbiterLogoProps {
  className?: string;
}

const ArbiterLogo: React.FC<ArbiterLogoProps> = ({ className }) => {
  return (
    <div className={className} style={{ display: "flex", alignItems: "center", gap: "8px" }}>
      <img
        src={brand.logo}
        alt={brand.name}
        width="56"
        height="56"
        style={{ borderRadius: "4px" }}
      />
      <span style={{ fontSize: "18px", fontWeight: 600, color: "var(--pf-t--global--text--color--regular)" }}>
        {brand.name}
      </span>
    </div>
  );
};

export default ArbiterLogo;
