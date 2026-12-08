"""Composition root of the platform: builds each context, wires the ports between them, subscribes
the outbox handlers and installs the routes on the gateway app.

This is the only module that knows every context; the contexts know only `shared` and the ports
they declare.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from kubbiai.auth import AuthenticationError
from kubbiai.platform.automation.adapters.model_client import ModelClient
from kubbiai.platform.automation.adapters.repository import SqlAutomationRepository
from kubbiai.platform.automation.adapters.routes import install_automation_routes
from kubbiai.platform.automation.adapters.skills import SKILLS
from kubbiai.platform.automation.application.generator import Generator
from kubbiai.platform.automation.application.runner import Runner
from kubbiai.platform.automation.application.service import AutomationService
from kubbiai.platform.demo_security import DEMO_SECURITY_TOOLS
from kubbiai.platform.identity.adapters.repository import SqlIdentityRepository
from kubbiai.platform.identity.adapters.routes import install_identity_routes
from kubbiai.platform.identity.application.service import IdentityService
from kubbiai.platform.integrations.adapters.alert_repository import SqlAlertSources
from kubbiai.platform.integrations.adapters.alert_routes import install_alert_routes
from kubbiai.platform.integrations.adapters.avatar_fetcher import AvatarFetcher
from kubbiai.platform.integrations.adapters.connector_client import ConnectorClient
from kubbiai.platform.integrations.adapters.connector_repository import SqlConnectorRepository
from kubbiai.platform.integrations.adapters.connector_runtime import ConnectorRuntime
from kubbiai.platform.integrations.adapters.edge_repository import SqlEdges
from kubbiai.platform.integrations.adapters.edge_routes import install_edge_routes
from kubbiai.platform.integrations.adapters.github_client import GitHubClient
from kubbiai.platform.integrations.adapters.github_repository import SqlGitHubRepository
from kubbiai.platform.integrations.adapters.google_client import GoogleClient
from kubbiai.platform.integrations.adapters.manifest_store import MANIFESTS
from kubbiai.platform.integrations.adapters.media_processor import MediaProcessor
from kubbiai.platform.integrations.adapters.meeting_repository import SqlMeetingRepository
from kubbiai.platform.integrations.adapters.meeting_routes import install_meeting_routes
from kubbiai.platform.integrations.adapters.model_forwarder import ModelForwarder
from kubbiai.platform.integrations.adapters.model_repository import SqlModelRepository
from kubbiai.platform.integrations.adapters.model_routes import install_model_routes
from kubbiai.platform.integrations.adapters.routes import install_connector_routes, install_github_routes
from kubbiai.platform.integrations.adapters.tool_repository import SqlToolGateway
from kubbiai.platform.integrations.adapters.tool_routes import install_tool_routes
from kubbiai.platform.integrations.application.accounts import GitHubAccounts
from kubbiai.platform.integrations.application.agent_tools import AgentTools
from kubbiai.platform.integrations.application.alert_sources import AlertSources
from kubbiai.platform.integrations.application.avatars import Avatars
from kubbiai.platform.integrations.application.connectors import ConnectorService
from kubbiai.platform.integrations.application.edges import Edges
from kubbiai.platform.integrations.application.github import GITHUB_DELIVERY, GitHubAutomation
from kubbiai.platform.integrations.application.github_setup import GitHubSetup
from kubbiai.platform.integrations.application.meetings import MeetingService
from kubbiai.platform.integrations.application.model_identity import ModelIdentity
from kubbiai.platform.integrations.application.models import ModelService
from kubbiai.platform.integrations.application.repository_code import RepositoryCode
from kubbiai.platform.integrations.application.tool_gateway import ToolGateway
from kubbiai.platform.knowledge.adapters.contextualizer import ModelContextualizer
from kubbiai.platform.knowledge.adapters.converters import DoclingConverter, LocalConverter
from kubbiai.platform.knowledge.adapters.embeddings import HashingEmbeddings, OpenAIEmbeddings
from kubbiai.platform.knowledge.adapters.repository import SqlKnowledgeRepository
from kubbiai.platform.knowledge.adapters.routes import install_knowledge_routes
from kubbiai.platform.knowledge.adapters.search_index import search_index
from kubbiai.platform.knowledge.adapters.skill_catalog import SKILL_CATALOG
from kubbiai.platform.knowledge.application.ingestion import Ingestion
from kubbiai.platform.knowledge.application.library import Library
from kubbiai.platform.knowledge.application.memory import Memory
from kubbiai.platform.knowledge.application.search import Search
from kubbiai.platform.knowledge.application.skills import UserSkills
from kubbiai.platform.knowledge.domain import repository_files
from kubbiai.platform.knowledge.domain.access import RunScope
from kubbiai.platform.operations.adapters.asset_enricher import AssetEnricher
from kubbiai.platform.operations.adapters.chat_repository import SqlChats
from kubbiai.platform.operations.adapters.chat_routes import install_chat_routes
from kubbiai.platform.operations.adapters.code_repository import SqlCode
from kubbiai.platform.operations.adapters.code_routes import install_code_routes
from kubbiai.platform.operations.adapters.dashboard_repository import SqlDashboards
from kubbiai.platform.operations.adapters.dashboard_routes import install_dashboard_routes
from kubbiai.platform.operations.adapters.egress_repository import SqlEgress
from kubbiai.platform.operations.adapters.egress_routes import install_egress_routes
from kubbiai.platform.operations.adapters.routes import install_operations_routes
from kubbiai.platform.operations.adapters.security_repository import SqlSecuritySurface
from kubbiai.platform.operations.adapters.security_routes import install_security_surface_routes
from kubbiai.platform.operations.adapters.workspace_repository import SqlWorkspaces
from kubbiai.platform.operations.adapters.workspace_routes import QUEUE as WORKSPACE_QUEUE
from kubbiai.platform.operations.adapters.workspace_routes import (
    install_environment_route,
    install_workspace_routes,
)
from kubbiai.platform.operations.application.approvals import WriteApprovals
from kubbiai.platform.operations.application.chat import Chat
from kubbiai.platform.operations.application.code import CodeRuns
from kubbiai.platform.operations.application.dashboards import Dashboards
from kubbiai.platform.operations.application.egress import EgressService
from kubbiai.platform.operations.application.security_surface import SecuritySurfaceService
from kubbiai.platform.operations.application.workspace_code import WorkspaceCode
from kubbiai.platform.operations.application.workspaces import WorkspaceService
from kubbiai.platform.shared.adapters.audit import SqlAudit
from kubbiai.platform.shared.adapters.db import Database
from kubbiai.platform.shared.adapters.http import API, Web, install_error_handler
from kubbiai.platform.shared.adapters.live import LiveFeed
from kubbiai.platform.shared.adapters.object_storage import LocalObjectStorage
from kubbiai.platform.shared.adapters.outbox import OutboxConsumer, SqlOutbox
from kubbiai.platform.shared.adapters.spa import APP_ROOT, install_spa
from kubbiai.platform.shared.adapters.worker import Worker
from kubbiai.platform.shared.domain import events
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import NotFound, Unauthenticated
from kubbiai.platform.work.adapters.conversation import SqlConversation
from kubbiai.platform.work.adapters.conversation_routes import install_conversation_routes
from kubbiai.platform.work.adapters.item_refs import SqlItemRefs
from kubbiai.platform.work.adapters.item_repository import SqlItemRepository
from kubbiai.platform.work.adapters.item_routes import install_item_routes
from kubbiai.platform.work.adapters.planning_repository import SqlPlanningRepository
from kubbiai.platform.work.adapters.planning_routes import install_planning_routes
from kubbiai.platform.work.adapters.repository import SqlWorkRepository
from kubbiai.platform.work.adapters.routes import install_work_routes
from kubbiai.platform.work.adapters.schemas import PydanticActionData
from kubbiai.platform.work.application.alert_intake import AlertIntake
from kubbiai.platform.work.application.automations import Automations
from kubbiai.platform.work.application.briefs import CardBriefs
from kubbiai.platform.work.application.collaboration import Collaboration
from kubbiai.platform.work.application.configuration import Configuration
from kubbiai.platform.work.application.conversation import Conversation
from kubbiai.platform.work.application.intake import Intake
from kubbiai.platform.work.application.items import ItemService
from kubbiai.platform.work.application.planning import Planning
from kubbiai.platform.work.application.reactions import WorkReactions
from kubbiai.platform.work.application.saved_views import SavedViews
from kubbiai.platform.work.application.sla import Sla
from kubbiai.platform.work.application.templates import Templates
from kubbiai.platform.work.application.views import WorkViews
from kubbiai.platform.work.application.workflow import Workflow
from kubbiai.policy import Denied, identity


def _read_only(kind: str, action_id: str) -> bool:
    """A dashboard may only call reads of the tool gateway (ADR 0012)."""
    manifest = MANIFESTS.get(kind)
    action = manifest.actions.get(action_id) if manifest is not None and manifest.limits else None
    return action is not None and not action.write


class Platform:
    def __init__(self, gateway, *, model_transport=None, connector_transport=None, github_transport=None):
        config = gateway.config
        self.gateway, self.config = gateway, config
        self.demo = config.mode == "demo"
        verify = gateway.settings.tls_context()
        self.db = Database(gateway.store.engine, gateway.store.cipher)
        self.audit, self.outbox = SqlAudit(self.db), SqlOutbox(self.db)
        # What the screens follow as it happens, e.g. an item's conversation (ADR 0008).
        self.live = LiveFeed(self.db)
        self.consumer = OutboxConsumer(self.db, self.outbox)
        self.worker = Worker(self.consumer)
        self.app_root = APP_ROOT

        # Identity and organization.
        self.identity = IdentityService(
            self.db, SqlIdentityRepository(self.db), self.audit, self.outbox, config.platform_admins
        )

        # Work.
        self.work_repo = SqlWorkRepository(self.db)
        self.workflow = Workflow(self.db, self.work_repo, self.audit, self.outbox, PydanticActionData())
        self.reactions = WorkReactions(self.workflow)
        self.views = WorkViews(self.workflow)
        # Work v3: items, collaboration, configuration and saved views (attachments on the object dir).
        self.item_repo = SqlItemRepository(self.db)
        self.items = ItemService(self.db, self.item_repo, self.work_repo, self.audit, self.outbox)
        self.collaboration = Collaboration(
            self.db, self.items, self.audit, LocalObjectStorage(config.platform_object_dir)
        )
        self.work_config = Configuration(self.db, self.items, self.audit)
        self.saved_views = SavedViews(self.db, self.items)
        # Work Onda B: sprints and reports, intake, automation rules, SLA, templates.
        planning_repo = SqlPlanningRepository(self.db)
        self.planning = Planning(self.db, self.items, planning_repo, self.audit)
        self.intake = Intake(self.db, self.items, planning_repo, self.audit, self.outbox)
        self.sla = Sla(self.db, self.items, planning_repo)
        item_refs = SqlItemRefs(self.db)
        self.sla.refs = item_refs
        self.alert_intake = AlertIntake(self.items, item_refs, self.collaboration)
        self.item_refs = item_refs
        self.work_rules = Automations(
            self.db, self.items, self.collaboration, planning_repo, self.audit, self.outbox
        )
        self.templates = Templates(self.db, self.items, planning_repo)
        self.briefs = CardBriefs(self.reactions)
        # The item's conversation with its AI (ADR 0008).
        conversation_store = SqlConversation(self.db)
        self.conversation = Conversation(self.db, self.workflow, conversation_store, self.live, self.audit)
        self.briefs.messages = conversation_store
        self.workflow.conversation, self.workflow.reactions = self.conversation, self.reactions

        # Integrations.
        self.github_client = GitHubClient(config, transport=github_transport, verify=verify)
        self.github_repo = SqlGitHubRepository(self.db)
        fetcher = AvatarFetcher(
            self.github_client.http, web_url=self.github_client.web_url, api_url=self.github_client.api_url
        )
        self.avatars = Avatars(self.github_repo, fetcher)
        self.github = GitHubAutomation(
            self.db, self.github_repo, self.audit, self.outbox, self.github_client, self.avatars
        )
        self.accounts = GitHubAccounts(self.github_repo, self.github_client, self.avatars)
        # Connecting GitHub through the platform: the App by manifest, installs, team repositories.
        self.github_setup = GitHubSetup(
            self.db, self.github_repo, self.audit, self.github_client, self.github
        )
        self.connector_client = ConnectorClient(transport=connector_transport, verify=verify)
        # Alert sources (ADR 0009): Elastic Security and CrowdStrike open items with SLA.
        # One HTTP pool for alert reads and tool actions; the gateway, not the pool, limits each tool.
        self.alert_runtime = ConnectorRuntime(
            transport=connector_transport, verify=verify, max_connections=64
        )
        # ADR 0011: the edges (datacenters), their executors and connections.
        self.edges = Edges(self.db, SqlEdges(self.db), self.audit)
        # ADR 0010: every call to a tool (reads and actions) waits its turn under the admin's limits.
        self.tool_gateway = ToolGateway(
            self.db, SqlToolGateway(self.db), self.audit, MANIFESTS, runtime=self.alert_runtime
        )
        self.alert_sources = AlertSources(
            self.db,
            SqlAlertSources(self.db),
            self.audit,
            self.outbox,
            self.alert_runtime,
            MANIFESTS,
            demo=self.demo,
            demo_tools=DEMO_SECURITY_TOOLS,
        )
        self.connectors = ConnectorService(
            self.db, SqlConnectorRepository(self.db), self.audit, self.connector_client, demo=self.demo
        )
        # Google Meet / Drive ingestion (native transcripts, FFmpeg keyframes, optional BYO audio).
        meeting_storage = LocalObjectStorage(config.platform_object_dir)
        self.google_client = GoogleClient(
            config, transport=connector_transport, verify=verify, demo=self.demo
        )
        self.media_processor = MediaProcessor(transport=connector_transport, verify=verify, demo=self.demo)
        self.meetings = MeetingService(
            self.db,
            SqlMeetingRepository(self.db),
            self.audit,
            self.outbox,
            meeting_storage,
            self.google_client,
            self.media_processor,
            demo=self.demo,
            default_concurrency=config.platform_meeting_concurrency,
        )

        # Model providers, catalog, policy and the proxy (ADR 0006).
        self.model_forwarder = ModelForwarder(transport=model_transport, verify=verify)
        self.models = ModelService(
            self.db,
            SqlModelRepository(self.db),
            self.audit,
            self.model_forwarder,
            demo=self.demo,
            proxy_url=config.platform_model_proxy_url or config.public_url,
        )
        # Keyless model credentials: the pod's vendor-audience tokens (docs/model-credentials.md).
        self.model_identity = ModelIdentity(
            self.db,
            self.models.repo,
            self.audit,
            self.model_forwarder,
            {
                "anthropic_wif": config.platform_anthropic_identity_token_file,
                "openai_wif": config.platform_openai_identity_token_file,
            },
            demo=self.demo,
        )
        self.models.identity = self.model_identity
        self.public_url = config.public_url

        # Automation.
        self.model = ModelClient(
            config.platform_model_url,
            config.platform_model,
            config.platform_model_key_file,
            demo=self.demo,
            transport=model_transport,
            verify=verify,
        )
        self.automation_repo = SqlAutomationRepository(self.db)
        generator = Generator(
            self.model,
            SKILLS,
            self.briefs.spec_errors,
            self.briefs.plan_errors,
            # The demo model streams its replies at a reading pace, like a real model.
            pace=config.platform_demo_stream_pace if self.demo else 0.0,
        )
        self.runner = Runner(
            self.db, self.automation_repo, self.outbox, generator, config.platform_ai_concurrency
        )
        self.automation = AutomationService(
            self.db, self.automation_repo, self.audit, self.outbox, self.runner
        )
        self.runner.live = self.automation.live = self.live

        # Operations.
        self.approvals = WriteApprovals(self.connectors)
        # ADR 0012: dashboards the AI makes in a chat and a team keeps, shares and versions.
        self.dashboards = Dashboards(
            self.db, SqlDashboards(self.db), self.audit, snapshots=config.platform_dashboard_snapshots
        )
        # Native Security Surface & Dual-Graph engine (Asset Graph + Investigation Graph + Evidence Store).
        self.asset_enricher = AssetEnricher(demo=self.demo, transport=connector_transport, verify=verify)
        self.security_surface = SecuritySurfaceService(
            self.db,
            SqlSecuritySurface(self.db),
            self.audit,
            self.asset_enricher,
            demo=self.demo,
        )

        # Knowledge.
        self.knowledge_index = search_index(self.db)
        knowledge_repo = SqlKnowledgeRepository(self.db, self.knowledge_index)
        storage = LocalObjectStorage(config.platform_object_dir)
        if config.platform_embedding_url:
            self.embeddings = OpenAIEmbeddings(
                config.platform_embedding_url,
                config.platform_embedding_model,
                config.platform_embedding_key_file,
                max_words=config.platform_embedding_max_words,
                verify=verify,
            )
        else:
            self.embeddings = HashingEmbeddings()
        self.converter = (
            DoclingConverter(config.platform_docling_url, LocalConverter(), verify=verify)
            if config.platform_docling_url
            else LocalConverter()
        )
        contextualizer = (
            ModelContextualizer(self.model.chat) if config.platform_knowledge_contextualize else None
        )
        self.library = Library(
            self.db, knowledge_repo, self.audit, self.outbox, storage, config.platform_curators
        )
        self.ingestion = Ingestion(
            self.db,
            knowledge_repo,
            self.audit,
            self.outbox,
            storage,
            self.converter,
            self.embeddings,
            contextualizer,
        )
        self.search = Search(
            self.library, self.knowledge_index, self.embeddings, floor=config.platform_knowledge_vector_floor
        )
        # docs/memory.md: what people and earlier turns taught the AI, read at the start of each turn.
        self.memory = Memory(self.library)
        self.skills = UserSkills(self.db, knowledge_repo, self.library, SKILL_CATALOG, self.audit)

        self._wire()
        self._subscribe()

    def _wire(self):
        identity_, work, github = self.identity, self.work_repo, self.github_repo
        teams = SimpleNamespace(
            team=identity_.team,
            teams=identity_.teams,
            team_subjects=identity_.team_subjects,
            directory=identity_.directory,
            apply_github_teams=identity_.apply_github_teams,
            unnamed_guests=identity_.unnamed_guests,
            name_guest=identity_.name_guest,
            link_github=identity_.link_github,
            unlink_github=identity_.unlink_github,
            person=identity_.person,
            actor=identity_.actor,
        )
        memberships = SimpleNamespace(team_ids=identity_.team_ids)

        identity_.products = SimpleNamespace(for_teams=lambda team_ids: work.products(team_ids))
        identity_.team_repos = SimpleNamespace(names=github.team_repo_names)
        identity_.avatars = SimpleNamespace(ids=self.avatars.ids)
        identity_.agents = SimpleNamespace(for_teams=self.automation.agents_for_teams)
        identity_.installations = SimpleNamespace(list=github.installations)
        identity_.humans = SimpleNamespace(is_human=self._is_human)

        self.workflow.teams = teams
        self.workflow.repositories = SimpleNamespace(
            managed=github.managed, team_repo_names=github.team_repo_names, pull_requests=github.card_prs
        )
        self.workflow.runs = SimpleNamespace(
            card_runs=self.automation.card_runs,
            run_state=self.automation.run_state,
            active_turn=self.automation.active_turn,
        )
        self.conversation.turns = SimpleNamespace(
            active_turn=self.automation.active_turn, stop_turn=self.automation.stop_turn
        )
        self.conversation.models = self.models
        self.alert_sources.teams = teams
        self.alert_sources.gateway = self.tool_gateway
        self.alert_sources.edges = self.edges
        self.tool_gateway.edges = self.edges
        self.edges.sources = SimpleNamespace(usage=self.alert_sources.usage)
        self.tool_gateway.sources = SimpleNamespace(
            connection=self.alert_sources.connection,
            connections=self.alert_sources.connections,
            system_connection=self.alert_sources.system_connection,
        )
        self.connectors.gateway = self.tool_gateway
        self.dashboards.tools = SimpleNamespace(
            call=self.tool_gateway.call,
            call_edges=self.tool_gateway.call_edges,
            connections=self.alert_sources.connections,
            enabled_edges=lambda: sorted(self.edges.enabled()),
            read_only=_read_only,
        )
        self.dashboards.teams = identity_.team

        def person_name(subject: str) -> str | None:
            person = identity_.person(subject)
            if person is not None:
                return person["display_name"]
            known = identity_.actor(subject)
            return known.name if known.roles else None

        self.dashboards.people = person_name
        self.dashboards.items = SimpleNamespace(ask=self.conversation.send)
        self.tool_gateway.people = SimpleNamespace(view=lambda subject: identity_.directory().view(subject))
        self.tool_teams = SimpleNamespace(team_subjects=identity_.team_subjects, actor=identity_.actor)
        self.alert_sources.sla = SimpleNamespace(covers=self.sla.covers, add_default=self.sla.add_default)
        self.alert_sources.items = SimpleNamespace(opened=self.item_refs.opened)
        self.alert_sources.spaces = SimpleNamespace(
            accepts=self.work_config.accepts, teams_accepting=self.work_config.teams_accepting
        )
        self.items.teams, self.items.repositories = teams, self.workflow.repositories
        self.items.pipeline = self.workflow
        self.workflow.items, self.workflow.collaboration = self.items, self.collaboration
        self.items.planning, self.collaboration.sla, self.work_rules.sla = self.planning, self.sla, self.sla
        self.intake.collaboration = self.collaboration
        # Every platform agent calls its model through the gateway's resolution and proxy path.
        self.models.teams = SimpleNamespace(team=identity_.team, actor=identity_.actor)
        self.model.via, self.model.via_stream = self.models.complete, self.models.complete_stream
        self.runner.models = self.automation.models = self.models
        self.intake.knowledge = self._related_knowledge
        # docs/memory.md: memories and the repository's instructions in every turn; what a turn may
        # teach is proposed by one call to the model that turn used (never the demo's scripted one).
        self.library.products = self._product_of
        self.runner.memory = self.memory
        learning = self.config.platform_memory_learn
        self.memory.complete = self._learning_completion if learning else None
        self.runner.learning = learning
        self.intake.models = self.models
        if self.model.configured and not self.model.synthetic:
            self.intake.model = self._triage_model

        cards = SimpleNamespace(
            team_of=lambda card_id: (work.card(card_id) or {}).get("team_id"),
            brief=self.briefs.brief,
            has_document=self.briefs.has_document,
            output_errors=self.briefs.output_errors,
            visible_card_ids=self._visible_card_ids,
            visible_card_id=lambda actor, key: self.workflow.visible_card(actor, key)["id"],
            keys=work.card_keys,
            card_ref=self._card_ref,
            product_settings=self._product_settings,
            plan_approval=self.workflow.plan_approval,
        )
        self.runner.cards, self.runner.memberships = cards, memberships
        # ADR 0010: agents call registered APIs and the connectors' read actions through the gateway.
        agent_tools = AgentTools(self.connectors, self.tool_gateway)
        agent_tools.dashboards = SimpleNamespace(publish=self._publish_dashboard)
        agent_tools.meetings = SimpleNamespace(
            has_visible=self.meetings.has_visible_meetings,
            call=self.meetings.agent_call,
        )
        agent_tools.security = SimpleNamespace(call=self.security_surface.agent_call)
        self.security_surface.teams = teams
        self.security_surface.artex_bridge = SimpleNamespace(
            has_connection=lambda actor: bool(self.alert_sources.connections(actor, "artex")),
            pull=self._pull_artex_surface,
        )
        self.meetings.teams = teams
        self.meetings.library = self.library
        self.runner.tools = SimpleNamespace(bindings=agent_tools.bindings, call=agent_tools.call)
        # ADR 0015: the Chat, for everyone — the person's tools (reads, and writes that wait for an
        # approval), the Biblioteca in their scope, and the model through the SOC area's policy.
        # ADR 0016: the AI's code runs on the cluster's pool or on the person's own computer.
        self.code = CodeRuns(self.db, SqlCode(self.db), self.live, audit=self.audit)
        # Task workspaces' network allowlist (docs/task-workspaces.md §6.1).
        self.egress = EgressService(self.db, SqlEgress(self.db), self.audit, self.outbox)
        identity_members = SqlIdentityRepository(self.db)
        admins = list(self.config.platform_admins)

        def approvers(team_id):
            leads = (
                [m["subject"] for m in identity_members.members([team_id]) if m.get("role") == "tech_lead"]
                if team_id
                else []
            )
            return leads or admins

        self.egress.approvers = approvers
        # Task workspaces (docs/task-workspaces.md): pods per agent turn, through the cluster runner.
        self.workspaces = WorkspaceService(
            self.db, SqlWorkspaces(self.db), self.live, self.egress, audit=self.audit
        )
        self.workspaces.proxy = self.config.platform_workspace_proxy
        self.workspaces.image = self.config.platform_workspace_image or None
        self.workspaces.queue = WORKSPACE_QUEUE
        github_client, github_repo = self.github_client, self.github_repo

        async def clone_token(repo: str) -> str:
            found = await asyncio.to_thread(github_repo.managed, repo)
            if found is None or not github_client.configured:
                raise RuntimeError("repository_not_managed")
            return await github_client.installation_token(
                found["installation_id"], (repo.split("/", 1)[1],), {"contents": "read", "metadata": "read"}
            )

        self.workspaces.clone_token = clone_token
        # The agent reads (and, with an approved plan, changes) the item's repositories.
        self.repository_code = RepositoryCode(github_client, github_repo)
        self.workspace_code = WorkspaceCode(self.workspaces, fallback=self.repository_code)
        self.runner.code = self.workspace_code
        # An approved plan's code is pushed to the item's `kubbi/` branch with a draft pull request.
        self.runner.publisher = self.github
        self.workflow.code_agent = self.workspaces.available
        self.chat = Chat(
            self.db,
            SqlChats(self.db),
            self.live,
            tools=SimpleNamespace(
                bindings=lambda subject, team_ids: agent_tools.bindings(
                    {"connector_ids": None}, subject, team_ids, writes=True
                ),
                call=agent_tools.call,
                decided=agent_tools.decided,
            ),
            models=self.models,
            knowledge=self._chat_knowledge,
            skills=SimpleNamespace(
                index_for=self.skills.index_prompt_for_run,
                read=self.skills.read_for_run,
            ),
            teams_of=lambda subject: self.identity.actor(subject).team_ids,
            code=self.code,
            memory=SimpleNamespace(
                context=lambda subject, team_ids: self.memory.context(subject, team_ids),
                remember=self._chat_remember,
                learn=self._chat_learn if self.memory.complete is not None else None,
                teams=self._team_names,
            ),
        )
        self.automation.cards, self.automation.memberships, self.automation.teams = cards, memberships, teams
        self.automation.tools = SimpleNamespace(usable=self.connectors.usable)
        self.connectors.teams = teams
        self.github.cards, self.github.teams = cards, teams
        self.github_setup.teams = teams
        self.accounts.teams = teams
        self.library.teams = teams
        self.github.knowledge = SimpleNamespace(
            wanted=repository_files.wanted,
            max_files=repository_files.MAX_FILES,
            max_bytes=repository_files.MAX_FILE_BYTES,
        )

    async def _publish_dashboard(self, run: dict, team_ids, arguments: dict) -> dict:
        """The dashboard tool of the platform's agents (ADR 0012), for the person who asked; made in
        an item's conversation, the dashboard remembers that item."""
        # Like every agent run: the requester in the run's teams, never with admin rights.
        known = await asyncio.to_thread(self.identity.actor, run["requested_by"])
        actor = Actor(known.subject, False, dict.fromkeys(team_ids, "dev"), known.name)
        origin = None
        if run.get("card_id"):
            card = await asyncio.to_thread(self.work_repo.card, run["card_id"])
            if card is not None:
                origin = {"kind": "item", "ref": card["key"], "title": card["title"][:200]}
        elif run.get("chat_id"):
            origin = {
                "kind": "chat",
                "ref": run["chat_id"],
                "title": str(run.get("chat_title") or "Chat")[:200],
            }
        return await self.dashboards.publish(actor, arguments, origin)

    async def _chat_knowledge(self, subject: str, team_ids, query: str) -> list[dict]:
        """The Chat's Biblioteca search: organization, the person's teams and their own documents."""
        return await self.search.search_for_run(
            RunScope(subject, frozenset(team_ids)), query, limit=5, per_resource=True
        )

    def _chat_remember(self, subject: str, arguments: dict) -> dict:
        """The Chat's `remember`: the person's own memory now, a shared one after its review."""
        actor = self.identity.actor(subject)
        return self.memory.remember(actor, arguments, {"kind": "chat"})

    def _team_names(self, team_ids) -> dict[int, str]:
        """The person's teams by name: the AI names a team, it never knows the ids."""
        found = {t: self.identity.team(t) for t in team_ids}
        return {t: team["name"] for t, team in found.items() if team}

    async def _learning_completion(self, context: dict, messages: list[dict], max_tokens: int = 4000) -> dict:
        """docs/memory.md: the model the turn used (its choice, or the person's resolution chain);
        the demo's scripted model teaches nothing, so it is not asked."""
        resolved = await asyncio.to_thread(
            self.models.resolve,
            context["subject"],
            context["area"],
            team_id=context.get("team_id"),
            choice=context.get("choice"),
            protocol="openai",
        )
        if self.model.synthetic:
            scripted = {p["id"] for source in ("config", "demo") for p in self.models.repo.by_source(source)}
            if resolved["provider_id"] in scripted:
                return {"content": ""}
        return await self.models.complete({**context, "resolved": resolved}, messages, max_tokens=max_tokens)

    def _chat_learn(self, subject: str, team_ids, session_id: str, transcript: str, choice=None):
        """A conversation's last messages go to the memory proposals (docs/memory.md)."""
        teams = sorted(team_ids)
        with self.db.begin() as tx:
            self.outbox.publish(
                tx,
                events.DomainEvent(
                    events.MEMORY_LEARN,
                    {
                        "subject": subject,
                        # A conversation is not about one team: its proposals are personal unless
                        # the person has a single team.
                        "team_id": teams[0] if len(teams) == 1 else None,
                        # What the person reaches: repeats of their teams' memories only count again.
                        "team_ids": teams,
                        "area": "soc",
                        "source": {"kind": "chat", "id": session_id},
                        "model_choice": choice,
                        "turn": transcript,
                    },
                ),
            )

    def _product_of(self, product_id) -> dict | None:
        found = self.work_repo.product(product_id)
        return {"id": found["id"], "team_id": found["team_id"], "name": found["name"]} if found else None

    async def _related_knowledge(self, subject: str, team_ids, query: str) -> list[dict]:
        """Knowledge a triage may point to, with the requester's and team's scope (nothing recorded)."""
        hits = await self.search.search_for_run(
            RunScope(subject, frozenset(team_ids)), query, limit=3, per_resource=True
        )
        return [{"ref": h["ref"], "title": h["title"], "section_path": h["section_path"]} for h in hits]

    async def _triage_model(self, messages: list[dict]) -> str:
        return (await self.model.chat(messages, max_tokens=400)).content

    def _is_human(self, subject: str) -> bool:
        try:
            return identity(self.gateway.policy.load(), subject).kind == "human"
        except Denied:
            return False

    def _visible_card_ids(self, actor) -> list[int]:
        return [c["id"] for c in self.work_repo.visible_cards(actor.subject, actor.admin, actor.team_ids)]

    def _repo_visible(self, actor, full_name: str) -> bool:
        """An admin, or a member of one of the repository's teams, sees it (the Environments view)."""
        found = self.github_repo.repo(full_name)
        if found is None or not found["present"]:
            return False
        return actor.admin or any(actor.member_of(t) for t in self.github_repo.repo_teams(found["id"]))

    def _card_ref(self, key: str) -> dict | None:
        card = self.work_repo.card_by_key(key)
        return {k: card[k] for k in ("id", "key", "repo", "team_id", "stage")} if card else None

    def _product_settings(self, card_id: int) -> dict:
        card = self.work_repo.card(card_id)
        product = self.work_repo.product(card["product_id"]) if card and card["product_id"] else None
        return {
            "dev_workflow": product["dev_workflow"] if product else None,
            "verify_check": product["verify_check"] if product else "verify-dev",
        }

    async def _pull_artex_surface(self, actor: Actor, team_id: int) -> dict:
        """Hybrid bridge: pulls live assets & findings from a connected ARTEX source via Tool Gateway."""
        conns = self.alert_sources.connections(actor, "artex")
        chosen = next((c for c in conns if c["team_id"] == team_id), conns[0] if conns else None)
        if chosen is None:
            return {"assets": [], "findings": [], "edge": None}
        sid = chosen["id"]
        edge = (chosen.get("settings") or {}).get("edge")
        assets_res = await self.tool_gateway.call(
            actor, "artex", "list_assets", {"source_id": sid, "params": {"limit": 200}}, agent=False
        )
        findings_res = await self.tool_gateway.call(
            actor,
            "artex",
            "list_findings",
            {"source_id": sid, "params": {"page": 1, "limit": 200}},
            agent=False,
        )
        return {
            "assets": (assets_res.get("result") or {}).get("assets") or [],
            "findings": (findings_res.get("result") or {}).get("items") or [],
            "edge": edge,
        }

    def _subscribe(self):
        def blocking(function):
            async def handler(event):
                await asyncio.to_thread(function, event)

            return handler

        async def run_requested(event):
            self.runner.launch([await asyncio.to_thread(self.automation.accept_run_request, event)])

        subscribe = self.consumer.register
        subscribe(events.NOTIFICATION_REQUESTED, blocking(self.identity.on_notification))
        subscribe(events.RUN_REQUESTED, run_requested)
        subscribe(events.RUN_FINISHED, blocking(self.reactions.run_finished))
        subscribe(events.PR_LINKED, blocking(self.reactions.pr_linked))
        subscribe(events.PR_CLOSED, blocking(self.reactions.pr_closed))
        subscribe(events.PR_FAILED, blocking(self.reactions.pr_failed))
        subscribe(events.CHECKS_UPDATED, blocking(self.reactions.checks_updated))
        subscribe(events.REVIEW_SUBMITTED, blocking(self.reactions.review_submitted))
        subscribe(events.DEPLOY_FINISHED, blocking(self.reactions.deploy_finished))
        subscribe(events.DEV_VERIFIED, blocking(self.reactions.dev_verified))
        subscribe(events.PLAN_READY, self.github.open_pr)
        subscribe(GITHUB_DELIVERY, self.github.process_delivery)
        subscribe(events.KNOWLEDGE_INGEST, self.ingestion.ingest)
        subscribe(events.KNOWLEDGE_REPO_FILES, blocking(self.ingestion.sync_repository))
        subscribe(events.MEMORY_LEARN, self.memory.learn)
        subscribe(events.WORK_ITEM_EVENT, blocking(self.work_rules.on_item_event))
        subscribe(events.WORK_INTAKE_SUBMITTED, self.intake.suggest)

        async def alerts_received(event):
            await asyncio.to_thread(self.alert_intake.on_alerts, event)
            await asyncio.to_thread(self.security_surface.on_alerts_received, event)

        subscribe(events.ALERTS_RECEIVED, alerts_received)
        subscribe(events.MEETING_INGEST, self.meetings.ingest)

    # Lifespan ----------------------------------------------------------------------------

    async def tick(self) -> list[int]:
        """The 30 s sweep: interrupted runs fail, due heartbeats start. Returns the runs started."""
        await asyncio.to_thread(self.automation.fail_stale_runs)
        run_ids = (
            await asyncio.to_thread(self.automation.queue_due_heartbeats) if self.model.configured else []
        )
        self.runner.launch(run_ids)
        # An App another replica created through the platform (docs/github.md).
        await self.github_setup.refresh()
        await self.github.prune()
        # Vectors of the configured embedding model for blocks that lack them (model change).
        await self.ingestion.backfill()
        # Model catalogs older than an hour; expired tickets.
        await self.models.refresh_due()
        await asyncio.to_thread(self.models.repo.prune_tickets, time.time())
        # Alert sources due for a read (ADR 0009).
        await self.alert_sources.read_due()
        await asyncio.to_thread(self.tool_gateway.prune)
        # Temporary dashboards past their 7 days, the trash after 30, expired snapshots and cache.
        await asyncio.to_thread(self.dashboards.prune)
        # Chat turns lost in a restart go back to idle (ADR 0015).
        await asyncio.to_thread(self.chat.recover)
        # Code jobs nobody took in time, and runners that vanished mid-job (ADR 0016).
        await asyncio.to_thread(self.code.sweep)
        # Task workspaces past their deadline, idle, never taken or never confirmed closed.
        await asyncio.to_thread(self.workspaces.sweep)
        # Live events older than a day: the snapshot rebuilds history from runs and messages.
        await asyncio.to_thread(self.live.prune)
        # SLA warnings and breaches; recurring items that are due.
        await asyncio.to_thread(self.sla.sweep)
        await asyncio.to_thread(self.templates.run_due)
        return run_ids

    async def start(self):
        await asyncio.to_thread(
            self.models.ensure_server_provider,
            self.config.platform_model_url,
            self.config.platform_model,
            self.config.platform_model_key_file,
            examples=self.demo,
        )
        await asyncio.to_thread(self.work_config.ensure_defaults)
        if self.demo:
            await asyncio.to_thread(self.work_config.seed_examples)
            await asyncio.to_thread(self.edges.ensure_demo, self.config.platform_demo_executor_tokens)
            await asyncio.to_thread(self.code.ensure_demo, self.config.platform_demo_code_runner_token)
        if hasattr(self.knowledge_index, "detect"):
            await asyncio.to_thread(self.knowledge_index.detect, self.db.engine)
        self.runner.start()
        await asyncio.to_thread(self.automation.fail_stale_runs)
        self.worker.every(self.tick)
        self.worker.start()
        self.tool_gateway.start()
        # The App the platform created, when the server configures none (docs/github.md).
        await asyncio.to_thread(self.github_setup.load)
        self.github.start()

    async def stop(self):
        await self.worker.stop()
        await self.tool_gateway.stop()
        await self.github.stop()
        await self.runner.stop()
        await self.model.aclose()
        await self.connector_client.aclose()
        await self.alert_runtime.aclose()
        await self.github_client.aclose()
        await self.google_client.aclose()
        await self.media_processor.aclose()
        if isinstance(self.embeddings, OpenAIEmbeddings):
            await self.embeddings.aclose()
        await self.model_forwarder.aclose()
        if isinstance(self.converter, DoclingConverter):
            await self.converter.aclose()

    async def settle(self):
        """Waits until runs, GitHub work and outbox reactions are all done (tests and demo checks)."""
        while True:
            await self.runner.wait()
            await self.github.settle()
            if self.chat.tasks:
                await asyncio.gather(*list(self.chat.tasks.values()), return_exceptions=True)
            handled = await self.consumer.drain()
            if not (
                handled or self.runner.tasks or self.github.tasks or self.github.syncing or self.chat.tasks
            ):
                return


def install_platform(app, gateway) -> Platform:
    platform = Platform(gateway, **gateway.platform_transports)
    app.state.platform = platform
    install_error_handler(app)

    def resolve(request):
        try:
            token, data = gateway.session(request)
        except (Denied, ValueError, AuthenticationError):
            raise Unauthenticated() from None

        def claims():
            try:
                return gateway.auth.claims(data["access_token"])
            except (ValueError, KeyError, TypeError, AuthenticationError):
                return {}

        return platform.identity.enter(data["subject"], data.get("tenant"), data.get("role"), claims)

    web = Web(resolve)

    def extra_stats(actor):
        return {
            "unread": platform.identity.unread(actor),
            "heartbeats": platform.automation.heartbeat_counts(actor),
        }

    install_identity_routes(app, web, platform.identity, lambda: platform.github_client.user_auth)
    install_work_routes(app, web, platform.workflow, platform.views, extra_stats)
    install_conversation_routes(app, web, platform.conversation, platform.live)
    install_item_routes(
        app, web, platform.items, platform.collaboration, platform.work_config, platform.saved_views
    )
    install_model_routes(app, web, platform.models, platform.model_identity, platform.public_url)
    install_planning_routes(
        app,
        web,
        platform.planning,
        platform.intake,
        platform.work_rules,
        platform.sla,
        platform.templates,
        platform.collaboration,
    )
    install_automation_routes(app, web, platform.automation)
    install_connector_routes(app, web, platform.connectors)
    install_alert_routes(app, web, platform.alert_sources)
    install_edge_routes(app, web, platform.edges)
    install_tool_routes(
        app,
        web,
        platform.tool_gateway,
        platform.tool_teams,
        demo=platform.demo,
        edges=platform.edges,
    )
    install_github_routes(
        app, gateway, web, platform.github, platform.accounts, platform.avatars, platform.github_setup
    )
    install_meeting_routes(app, gateway, web, platform.meetings)
    install_operations_routes(app, web, platform.approvals)
    install_security_surface_routes(app, web, platform.security_surface)
    install_dashboard_routes(app, web, platform.dashboards)
    install_chat_routes(app, web, platform.chat, platform.live)
    install_code_routes(app, web, platform.code, platform.live)
    install_egress_routes(app, web, platform.egress, platform.code)
    install_workspace_routes(app, platform.workspaces, platform.code, platform.live)
    install_environment_route(app, web, platform.workspace_code, platform._repo_visible)
    install_knowledge_routes(
        app, web, platform.library, platform.search, platform.skills, memory=platform.memory
    )

    @app.api_route(API + "/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def unknown(rest: str):
        # Keep unknown API paths out of the workspace proxy catch-all.
        raise NotFound("not_found")

    if platform.demo:
        from kubbiai.platform.demo import install_demo_api

        install_demo_api(app, gateway.config.encryption_key_file)
    install_spa(app, gateway, platform, (platform.github_client.web_url,))
    return platform
