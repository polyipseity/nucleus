# LibreOffice managed XCU baseline: configured across all platforms by merging
# managed entries into registrymodifications.xcu.
#
# RemovePersonalInfoOnSaving strips author, timestamps, and editing duration on
# save; clearing UserProfile/Data keeps identity fields out in the first place.
# Welcome suppression disables the first-run and "What's New" dialogs, and
# update-check entries silence the background update nag.
{
  lib,
  libreOfficeDefaultSettings,
  ...
}:
let
  # Each becomes an empty-string XCU entry under /org.openoffice.UserProfile/Data.
  userProfileDataFields = [
    "c"
    "country"
    "facsimiletelephonenumber"
    "givenname"
    "homephone"
    "initials"
    "l"
    "mail"
    "o"
    "office"
    "organisational-unit"
    "postalcode"
    "position"
    "sn"
    "state"
    "street"
    "telephonenumber"
    "title"
    "url"
  ];

  # XCU item path for user profile data.
  userProfilePath = "/org.openoffice.UserProfile/Data";

  # XCU item path for the save-time metadata stripping toggle.
  scriptingPath = "/org.openoffice.Office.Common/Security/Scripting";

  # Suppress the first-run welcome and "What's New" dialogs.
  welcomeSuppressionEntries = [
    {
      path = "/org.openoffice.Office.Common/Misc";
      name = "FirstRun";
      value = "false";
    }
    {
      path = "/org.openoffice.Setup/Product";
      name = "WhatsNewDialog";
      value = "false";
    }
  ];

  # Disable the online update check and auto-download nag.
  # WHY: nucleus manages LibreOffice through the host package manager; the
  # in-app updater is redundant and produces a nag dialog.
  # ref: /Applications/LibreOffice.app/Contents/Resources/registry/onlineupdate.xcd
  # Jobs/Jobs/UpdateCheck/Arguments AutoCheckEnabled (default true) and
  # AutoDownloadEnabled (default false).
  updateCheckEntries = [
    {
      path = "/org.openoffice.Office.Jobs/Jobs/UpdateCheck/Arguments";
      name = "AutoCheckEnabled";
      value = "false";
    }
    {
      path = "/org.openoffice.Office.Jobs/Jobs/UpdateCheck/Arguments";
      name = "AutoDownloadEnabled";
      value = "false";
    }
  ];

  # Managed entries from the per-user overlay settings.
  removePersonalInfoEntries =
    if libreOfficeDefaultSettings.removePersonalInfoOnSave then
      [
        {
          path = scriptingPath;
          name = "RemovePersonalInfoOnSaving";
          value = "true";
        }
      ]
    else
      [ ];

  clearUserProfileEntries =
    if libreOfficeDefaultSettings.clearUserProfileData then
      map (field: {
        path = userProfilePath;
        name = field;
        value = "";
      }) userProfileDataFields
    else
      [ ];

  extraEntries = libreOfficeDefaultSettings.extraSettings or [ ];

  # Combined list of all managed XCU entries.
  libreOfficeManagedXcuEntries =
    welcomeSuppressionEntries
    ++ updateCheckEntries
    ++ removePersonalInfoEntries
    ++ clearUserProfileEntries
    ++ extraEntries;

  # Rendered as "path|name|value" triples.
  renderXcuEntry = entry: "${entry.path}|${entry.name}|${entry.value}";

  # Shell-escaped argument string for the merge script.
  libreOfficeMergeArgs = builtins.concatStringsSep " " (
    map (entry: lib.escapeShellArg (renderXcuEntry entry)) libreOfficeManagedXcuEntries
  );

  # Platform-specific XCU file paths.
  libreOfficeDarwinXcuPath = "$HOME/Library/Application Support/LibreOffice/4/user/registrymodifications.xcu";
  libreOfficeLinuxXcuPath = "$HOME/.config/libreoffice/4/user/registrymodifications.xcu";
in
{
  inherit
    libreOfficeManagedXcuEntries
    libreOfficeMergeArgs
    libreOfficeDarwinXcuPath
    libreOfficeLinuxXcuPath
    ;
}
