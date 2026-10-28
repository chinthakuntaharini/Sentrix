/**
 * License Plate State & Regional Parser for Sentrix
 */

const STATE_MAP = {
  "MH": { name: "Maharashtra", zone: "West", color: "#00f2fe" },
  "DL": { name: "Delhi NCR", zone: "North", color: "#ff007f" },
  "KA": { name: "Karnataka", zone: "South", color: "#10b981" },
  "TS": { name: "Telangana", zone: "South", color: "#f59e0b" },
  "TG": { name: "Telangana", zone: "South", color: "#f59e0b" },
  "AP": { name: "Andhra Pradesh", zone: "South", color: "#6366f1" },
  "TN": { name: "Tamil Nadu", zone: "South", color: "#ec4899" },
  "HR": { name: "Haryana", zone: "North", color: "#3b82f6" },
  "UP": { name: "Uttar Pradesh", zone: "North", color: "#8b5cf6" },
  "GJ": { name: "Gujarat", zone: "West", color: "#14b8a6" },
  "RJ": { name: "Rajasthan", zone: "North", color: "#f97316" },
  "KL": { name: "Kerala", zone: "South", color: "#06b6d4" },
  "WB": { name: "West Bengal", zone: "East", color: "#eab308" },
  "MP": { name: "Madhya Pradesh", zone: "Central", color: "#84cc16" },
  "PB": { name: "Punjab", zone: "North", color: "#a855f7" },
  "CH": { name: "Chandigarh", zone: "North", color: "#64748b" },
  "OD": { name: "Odisha", zone: "East", color: "#0284c7" },
  "BR": { name: "Bihar", zone: "East", color: "#d97706" },
  "UK": { name: "Uttarakhand", zone: "North", color: "#059669" },
  "HP": { name: "Himachal Pradesh", zone: "North", color: "#0284c7" },
  "GA": { name: "Goa", zone: "West", color: "#e11d48" },
  "JH": { name: "Jharkhand", zone: "East", color: "#9333ea" },
  "AS": { name: "Assam", zone: "North-East", color: "#16a34a" },
  "CG": { name: "Chhattisgarh", zone: "Central", color: "#65a30d" },
  "JK": { name: "Jammu & Kashmir", zone: "North", color: "#7c3aed" },
  "LA": { name: "Ladakh", zone: "North", color: "#7c3aed" },
  "AR": { name: "Arunachal Pradesh", zone: "North-East", color: "#16a34a" },
  "ML": { name: "Meghalaya", zone: "North-East", color: "#16a34a" },
  "MN": { name: "Manipur", zone: "North-East", color: "#16a34a" },
  "MZ": { name: "Mizoram", zone: "North-East", color: "#16a34a" },
  "NL": { name: "Nagaland", zone: "North-East", color: "#16a34a" },
  "SK": { name: "Sikkim", zone: "North-East", color: "#16a34a" },
  "TR": { name: "Tripura", zone: "North-East", color: "#16a34a" },
  "PY": { name: "Puducherry", zone: "South", color: "#ec4899" },
  "AN": { name: "Andaman & Nicobar", zone: "South", color: "#0891b2" },
  "LD": { name: "Lakshadweep", zone: "South", color: "#0891b2" },
  "DD": { name: "Dadra & Nagar Haveli and Daman & Diu", zone: "West", color: "#14b8a6" },
  "DN": { name: "Dadra & Nagar Haveli and Daman & Diu", zone: "West", color: "#14b8a6" },
  "BH": { name: "Bharat Series", zone: "National", color: "#f43f5e" }
};

function parseLicensePlate(rawPlate) {
  if (!rawPlate) return { code: "UNK", name: "Unknown", color: "#64748b" };

  const clean = rawPlate.replace(/[^A-Z0-9]/gi, '').toUpperCase();
  const prefix = clean.substring(0, 2);

  if (STATE_MAP[prefix]) {
    return {
      code: prefix,
      name: STATE_MAP[prefix].name,
      zone: STATE_MAP[prefix].zone,
      color: STATE_MAP[prefix].color
    };
  }

  if (clean.length >= 4 && clean.substring(2, 4) === 'BH') {
    return {
      code: "BH",
      name: "Bharat Series (All-India)",
      zone: "National",
      color: "#f43f5e"
    };
  }

  return {
    code: "OTH",
    name: "Other State",
    zone: "General",
    color: "#64748b"
  };
}
