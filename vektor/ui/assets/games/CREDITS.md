# Game artwork

## What this build ships

Vektor's own drawings for the supported games (`<game>/hero.svg`, `logo.svg`, `icon.svg`, made by
`tools/make_game_art.py`) and the plain name cards it draws for every other game. Game names are used only
to say which game a profile or picture is for.

The only publisher art included is **Elite Dangerous** (`elite/hero.jpg`, `logo.png`, `icon.jpg`, from its
Steam store page, listed in `sources.json`), under Frontier Developments' media usage rules for
non-commercial fan projects:

> © Anwar Khan. Vektor was created using assets and imagery from Elite Dangerous, with the permission of Frontier
> Developments plc, for non-commercial purposes. It is not endorsed by nor reflects the views or opinions
> of Frontier Developments and no employee of Frontier Developments was involved in the making of it.

Elite, Elite Dangerous and their logos are trademarks of Frontier Developments plc.

## Pictures from your own launchers

For any other game, Vektor shows the art that your own launcher already keeps for the games you have
(`vektor/games/platforms.py`): Steam's local library cache, the tile and splash screen in an Xbox app
game's folder, and GOG's icon. If "Fetch art from your launchers" is on, missing pictures for games
installed through Steam or Epic are downloaded from that launcher's own servers onto your PC
(`%APPDATA%\Vektor\art`). None of it is part of Vektor or redistributed by it; it belongs to the games'
publishers.

## Not affiliated

Vektor is an independent, free project. It isn't affiliated with, endorsed by or sponsored by any game's
developer or publisher, or by Valve, Epic Games, Microsoft or GOG. All game names are trademarks of their
owners.
