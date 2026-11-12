from langchain_core.runnables import Runnable

from agent.models import Category
from agent.nodes._reviewer import ReviewerNode, build_reviewer


def build_logic_reviewer(model: Runnable) -> ReviewerNode:
    return build_reviewer(Category.logic, model)
