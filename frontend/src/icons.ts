// Material Symbols (outlined, weight 400), inlined as SVG. Only the icons the
// page uses are bundled; add an import here to use another one.

import add from "@material-symbols/svg-400/outlined/add.svg";
import archive from "@material-symbols/svg-400/outlined/archive.svg";
import unarchive from "@material-symbols/svg-400/outlined/unarchive.svg";
import arrowDropDown from "@material-symbols/svg-400/outlined/arrow_drop_down.svg";
import calendarMonth from "@material-symbols/svg-400/outlined/calendar_month.svg";
import merge from "@material-symbols/svg-400/outlined/merge.svg";
import print from "@material-symbols/svg-400/outlined/print.svg";
import restaurant from "@material-symbols/svg-400/outlined/restaurant.svg";
import skillet from "@material-symbols/svg-400/outlined/skillet.svg";
import sort from "@material-symbols/svg-400/outlined/sort.svg";
import sortByAlpha from "@material-symbols/svg-400/outlined/sort_by_alpha.svg";
import tag from "@material-symbols/svg-400/outlined/tag.svg";
import arrowDownward from "@material-symbols/svg-400/outlined/arrow_downward.svg";
import arrowUpward from "@material-symbols/svg-400/outlined/arrow_upward.svg";
import block from "@material-symbols/svg-400/outlined/block.svg";
import check from "@material-symbols/svg-400/outlined/check.svg";
import chevronLeft from "@material-symbols/svg-400/outlined/chevron_left.svg";
import chevronRight from "@material-symbols/svg-400/outlined/chevron_right.svg";
import close from "@material-symbols/svg-400/outlined/close.svg";
import deleteIcon from "@material-symbols/svg-400/outlined/delete.svg";
import edit from "@material-symbols/svg-400/outlined/edit.svg";
import download from "@material-symbols/svg-400/outlined/download.svg";
import openInNew from "@material-symbols/svg-400/outlined/open_in_new.svg";
import rotateLeft from "@material-symbols/svg-400/outlined/rotate_left.svg";
import rotateRight from "@material-symbols/svg-400/outlined/rotate_right.svg";
import darkMode from "@material-symbols/svg-400/outlined/dark_mode.svg";
import lightMode from "@material-symbols/svg-400/outlined/light_mode.svg";
import description from "@material-symbols/svg-400/outlined/description.svg";
import arrowDown from "@material-symbols/svg-400/outlined/keyboard_arrow_down.svg";
import arrowUp from "@material-symbols/svg-400/outlined/keyboard_arrow_up.svg";
import image from "@material-symbols/svg-400/outlined/image.svg";
import link from "@material-symbols/svg-400/outlined/link.svg";
import linkOff from "@material-symbols/svg-400/outlined/link_off.svg";
import upload from "@material-symbols/svg-400/outlined/upload.svg";
import logout from "@material-symbols/svg-400/outlined/logout.svg";
import menuBook from "@material-symbols/svg-400/outlined/menu_book.svg";
import schedule from "@material-symbols/svg-400/outlined/schedule.svg";
import search from "@material-symbols/svg-400/outlined/search.svg";
import tune from "@material-symbols/svg-400/outlined/tune.svg";

const ICONS = {
  add, archive, unarchive, block, check, close, description, download, edit, image, link, logout, merge, print, restaurant, schedule, search, skillet, sort, tag, tune, upload,
  link_off: linkOff,
  dark_mode: darkMode,
  light_mode: lightMode,
  arrow_drop_down: arrowDropDown,
  calendar_month: calendarMonth,
  sort_by_alpha: sortByAlpha,
  delete: deleteIcon,
  arrow_upward: arrowUpward,
  arrow_downward: arrowDownward,
  chevron_left: chevronLeft,
  chevron_right: chevronRight,
  arrow_up: arrowUp,
  arrow_down: arrowDown,
  menu_book: menuBook,
  open_in_new: openInNew,
  rotate_left: rotateLeft,
  rotate_right: rotateRight,
};

export type IconName = keyof typeof ICONS;

/** An icon as inline SVG markup; sized by the font size, coloured by `color`. */
export function icon(name: IconName, className = ""): string {
  return ICONS[name].replace(
    "<svg ",
    `<svg class="icon${className ? ` ${className}` : ""}" aria-hidden="true" focusable="false" fill="currentColor" `,
  ).replace(/ width="48" height="48"/, "");
}
