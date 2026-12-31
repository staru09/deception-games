from llm_players.llm_constants import LLM_CONFIG_KEY, ASYNC_TYPE_KEY, SCHEDULE_THEN_GENERATE_TYPE
from llm_players.schedule_then_generate_player import ScheduleThenGeneratePlayer


def llm_player_factory(player_config):
    assert player_config[LLM_CONFIG_KEY][ASYNC_TYPE_KEY] == SCHEDULE_THEN_GENERATE_TYPE
    return ScheduleThenGeneratePlayer(**player_config)
