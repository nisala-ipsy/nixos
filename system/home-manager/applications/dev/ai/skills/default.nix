{
  inputs,
  config,
  lib,
  ...
}:
let
  ai = config.features.development.ai;

  # Every subdirectory (or symlink to one) here with a SKILL.md is a skill,
  # following the Agent Skills spec. No separate names list.
  skillNames = builtins.attrNames (
    lib.filterAttrs (name: type: type != "regular" && builtins.pathExists (./. + "/${name}/SKILL.md")) (
      builtins.readDir ./.
    )
  );

  mountSkills =
    prefix:
    lib.listToAttrs (
      map (name: {
        name = "${prefix}/${name}";
        value.source = ./. + "/${name}";
      }) skillNames
    );
in
{
  # Shared Agent Skills tree. Gated on ai.enable so any agent that reads
  # ~/.agents/skills (Pi, Cursor CLI, OpenCode) gets the same skills. Claude
  # Code only reads ~/.claude/skills, so when that agent is enabled the whole
  # directory is an out-of-store link to ~/.agents/skills: skills added there
  # by hand show up in Claude Code without a rebuild. claude.ai's synced/ and
  # .trash/ land in ~/.agents/skills as a result. On activation, home-manager
  # moves a hand-installed skill of the same name aside to <name>.hm-backup
  # (backupFileExtension) in the same directory, where agents still load it;
  # delete it once reviewed. Claude Code cloud sessions get the same skills
  # from ../cloud/setup.sh.
  #
  # frontend-design comes from Anthropic's official plugin, which Claude Code
  # disables while this tree is mounted (enabledPlugins in ../claude.nix), so
  # it loads once.
  config = lib.mkIf ai.enable (
    lib.mkMerge [
      {
        home.file = mountSkills ".agents/skills" // {
          ".agents/skills/frontend-design".source =
            "${inputs.claude-plugins-official}/plugins/frontend-design/skills/frontend-design";
        };
      }
      (lib.mkIf ai.claude.enable {
        home.file.".claude/skills".source =
          config.lib.file.mkOutOfStoreSymlink "${config.home.homeDirectory}/.agents/skills";
      })
    ]
  );
}
