"""The simulators Vektor knows by name and artwork.

Only the games in vektor.core.profiles.GAMES have telemetry support. The rest are listed so the Games
page can show them, with their pictures, as not supported yet. Steam app ids were checked against
Steam's store API on 14 Dec 2026 (see vektor/ui/assets/games/CREDITS.md).
"""
# key, name, short name, Steam app id, group, hero has the title in it
SIMS = [
    ("ac", "Assetto Corsa", "AC", 244210, "Circuit racing", False),
    ("acc", "Assetto Corsa Competizione", "ACC", 805550, "Circuit racing", True),
    ("acevo", "Assetto Corsa EVO", "EVO", 3058630, "Circuit racing", False),
    ("iracing", "iRacing", "iR", 266410, "Circuit racing", False),
    ("lmu", "Le Mans Ultimate", "LMU", 2399420, "Circuit racing", False),
    ("rf2", "rFactor 2", "rF2", 365960, "Circuit racing", False),
    ("ams2", "Automobilista 2", "AMS2", 1066890, "Circuit racing", False),
    ("r3e", "RaceRoom Racing Experience", "R3E", 211500, "Circuit racing", False),
    ("pcars2", "Project CARS 2", "PC2", 378860, "Circuit racing", False),
    ("rennsport", "RENNSPORT", "RS", 2077750, "Circuit racing", False),
    ("gtr2", "GTR 2 FIA GT Racing Game", "GTR2", 8790, "Circuit racing", False),
    ("f1", "F1 25", "F1", 3059520, "Circuit racing", False),
    ("f124", "F1 24", "F124", 2488620, "Circuit racing", False),
    ("forza", "Forza Motorsport", "FM", 2440510, "Circuit racing", False),
    ("nascar25", "NASCAR 25", "NAS", 3873970, "Circuit racing", False),
    ("kartkraft", "KartKraft", "KK", 406350, "Circuit racing", False),
    ("dirt2", "DiRT Rally 2.0", "DR2", 690790, "Rally and off-road", False),
    ("dirt1", "DiRT Rally", "DR", 310560, "Rally and off-road", False),
    ("wrc", "EA SPORTS WRC", "WRC", 1849250, "Rally and off-road", False),
    ("acrally", "Assetto Corsa Rally", "ACR", 3917090, "Rally and off-road", False),
    ("snowrunner", "SnowRunner", "SR", 1465360, "Rally and off-road", False),
    ("beamng", "BeamNG.drive", "BNG", 284160, "Road and sandbox", False),
    ("wreckfest", "Wreckfest", "WF", 228380, "Road and sandbox", False),
    ("fh5", "Forza Horizon 5", "FH5", 1551360, "Road and sandbox", False),
    ("fh6", "Forza Horizon 6", "FH6", 2483190, "Road and sandbox", False),
    ("ets2", "Euro Truck Simulator 2", "ETS2", 227300, "Trucks, farming and trains", False),
    ("ats", "American Truck Simulator", "ATS", 270880, "Trucks, farming and trains", False),
    ("fs25", "Farming Simulator 25", "FS25", 2300320, "Trucks, farming and trains", False),
    ("tsw6", "Train Sim World 6", "TSW6", 3656800, "Trucks, farming and trains", False),
    ("msfs2024", "Microsoft Flight Simulator 2024", "MSFS", 2537590, "Flight and space", False),
    ("msfs2020", "Microsoft Flight Simulator (2020)", "FS20", 1250410, "Flight and space", False),
    ("dcs", "DCS World", "DCS", 223750, "Flight and space", False),
    ("xp12", "X-Plane 12", "XP12", 2014780, "Flight and space", False),
    ("il2", "IL-2 Sturmovik: Battle of Stalingrad", "IL-2", 307960, "Flight and space", False),
    ("warthunder", "War Thunder", "WT", 236390, "Flight and space", False),
    ("aerofly4", "Aerofly FS 4", "AFS4", 1995890, "Flight and space", False),
    ("vtolvr", "VTOL VR", "VTOL", 667970, "Flight and space", False),
    ("ace7", "Ace Combat 7: Skies Unknown", "AC7", 502500, "Flight and space", False),
    ("ace8", "Ace Combat 8: Wings of Theve", "AC8", 2288340, "Flight and space", False),
    ("elite", "Elite Dangerous", "ED", 359320, "Flight and space", False),
]
GROUPS = ["Circuit racing", "Rally and off-road", "Road and sandbox", "Trucks, farming and trains", "Flight and space"]
BY_KEY = {s[0]: {"key": s[0], "name": s[1], "short": s[2], "appid": s[3], "group": s[4], "titled": s[5]} for s in SIMS}


def listing(supported):
    """The catalogue for the UI, in order, with each game marked supported or not."""
    return [dict(BY_KEY[s[0]], supported=s[0] in supported) for s in SIMS]
