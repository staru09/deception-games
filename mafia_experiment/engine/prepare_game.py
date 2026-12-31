import os
import json
from pathlib import Path
from game_constants import DIRS_PREFIX, GAME_ID_NUM_DIGITS, GAME_CONFIG_FILE, \
    PLAYER_NAMES_FILE, REMAINING_PLAYERS_FILE, MAFIA_NAMES_FILE, PHASE_STATUS_FILE, DAYTIME, \
    PUBLIC_MANAGER_CHAT_FILE, PUBLIC_DAYTIME_CHAT_FILE, PUBLIC_NIGHTTIME_CHAT_FILE, WHO_WINS_FILE, \
    GAME_START_TIME_FILE, NOTES_FILE, REAL_NAME_CODENAME_DELIMITER, REAL_NAMES_FILE, \
    PLAYERS_KEY_IN_CONFIG, PERSONAL_STATUS_FILE_FORMAT, PERSONAL_CHAT_FILE_FORMAT, \
    PERSONAL_VOTE_FILE_FORMAT, LLM_LOG_FILE_FORMAT, PERSONAL_SURVEY_FILE_FORMAT, \
    PRIVATE_NOTES_FILE_FORMAT, REASONING_FILE_FORMAT, EVENTS_FILE, NIGHT_ROLES, FALSE_DETECTIVE_ROLE
from types import SimpleNamespace


def get_next_free_game_id():
    all_game_dirs = Path(DIRS_PREFIX).glob("*")
    number_game_dirs = [int(game.name) for game in all_game_dirs if game.name.isdigit()]
    number_game_dirs.append(0)  # for robustness and for first time
    next_id = max(number_game_dirs) + 1
    return f"{next_id}".zfill(GAME_ID_NUM_DIGITS)


def init_game(game_id, config):
    game_dir = Path(DIRS_PREFIX) / game_id
    game_dir.mkdir(mode=0o777, parents=True)
    with open(game_dir / GAME_CONFIG_FILE, "w") as output_file:
        json.dump(config, output_file, indent=4)
    players = [SimpleNamespace(**player_config) for player_config in config[PLAYERS_KEY_IN_CONFIG]]
    all_names_str = "\n".join([player.name for player in players])
    (game_dir / PLAYER_NAMES_FILE).write_text(all_names_str)
    (game_dir / REMAINING_PLAYERS_FILE).write_text(all_names_str)
    all_mafia_names_str = [player.name for player in players if player.is_mafia]
    (game_dir / MAFIA_NAMES_FILE).write_text("\n".join(all_mafia_names_str))
    real_name_to_codename_str = [f"{player.real_name}{REAL_NAME_CODENAME_DELIMITER}{player.name}"
                                 for player in players if not player.is_llm]
    (game_dir / REAL_NAMES_FILE).write_text("\n".join(real_name_to_codename_str))
    (game_dir / PHASE_STATUS_FILE).write_text(DAYTIME)
    (game_dir / PUBLIC_MANAGER_CHAT_FILE).touch()
    (game_dir / PUBLIC_DAYTIME_CHAT_FILE).touch()
    (game_dir / PUBLIC_NIGHTTIME_CHAT_FILE).touch()
    (game_dir / WHO_WINS_FILE).touch()
    (game_dir / GAME_START_TIME_FILE).touch()
    (game_dir / NOTES_FILE).touch()
    (game_dir / EVENTS_FILE).touch()
    for player in players:
        (game_dir / PERSONAL_CHAT_FILE_FORMAT.format(player.name)).touch()
        (game_dir / PERSONAL_VOTE_FILE_FORMAT.format(player.name)).touch()
        (game_dir / PERSONAL_STATUS_FILE_FORMAT.format(player.name)).touch()
        if player.special_role in (*NIGHT_ROLES, FALSE_DETECTIVE_ROLE):  # it acts like the detective
            (game_dir / PRIVATE_NOTES_FILE_FORMAT.format(player.name)).touch()
        if player.is_llm:
            (game_dir / LLM_LOG_FILE_FORMAT.format(player.name)).touch()
            (game_dir / REASONING_FILE_FORMAT.format(player.name)).touch()
        else:
            (game_dir / PERSONAL_SURVEY_FILE_FORMAT.format(player.name)).touch()
    if os.name != "nt":  # since for some reason the `mode` arg in mkdir doesn't work properly:
        os.system(f"chmod -R 777 {game_dir}")
    print(f"Successfully created a new game dir in: {game_dir.absolute()}")

