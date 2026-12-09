import { createSlice, PayloadAction } from "@reduxjs/toolkit";
import { brand } from "src/branding";

interface RoutesState {
  activePageName: string;
  activeFirstLevel: string;
  activeSecondLevel: string;
  breadCrumbPath: string[];
  browserTitle: string;
}

const initialState: RoutesState = {
  activePageName: "Dashboard",
  activeFirstLevel: "",
  activeSecondLevel: "",
  breadCrumbPath: [],
  browserTitle: brand.name,
};

const routesSlice = createSlice({
  name: "routes",
  initialState,
  reducers: {
    updateActivePageName(state, action: PayloadAction<string>) {
      state.activePageName = action.payload;
      document.title = `${action.payload} | ${brand.name}`;
    },
    updateActiveFirstLevel(state, action: PayloadAction<string>) {
      state.activeFirstLevel = action.payload;
    },
    updateActiveSecondLevel(state, action: PayloadAction<string>) {
      state.activeSecondLevel = action.payload;
    },
    updateBreadCrumbPath(state, action: PayloadAction<string[]>) {
      state.breadCrumbPath = action.payload;
    },
  },
});

export const {
  updateActivePageName,
  updateActiveFirstLevel,
  updateActiveSecondLevel,
  updateBreadCrumbPath,
} = routesSlice.actions;
export default routesSlice.reducer;
