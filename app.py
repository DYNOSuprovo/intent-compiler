"""
Intent Compiler: The Compiler for Human Intent
A Multi-Agent Software Architecture Synthesis Tool

This implements the full 4-stage compilation pipeline:
- Stage 1: Analyst Agent (Requirement Deconstruction)
- Stage 2: Architect Agent (Domain Decomposition) 
- Stage 3: Data Engineer Agent (Schema Blueprinting)
- Stage 4: Lead Developer Agent (Behavioral Logic Synthesis)

Features:
- LangGraph for stateful, cyclic orchestration
- Wizard-style UI with human-in-the-loop approval
- Self-correction loops for syntax validation
- Persistent state via MemorySaver
"""

import streamlit as st
from dotenv import load_dotenv
import os
import json
import re
import uuid
from typing import TypedDict, Annotated, Literal, Optional
from pydantic import BaseModel, Field

# LangGraph imports
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.checkpoint.memory import MemorySaver

# LangChain imports
from langchain_groq import ChatGroq
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage

# Load environment variables
load_dotenv()

# ============================================================================
# PYDANTIC MODELS - Structured Output Schemas
# ============================================================================

class Requirement(BaseModel):
    """A single requirement extracted from business intent."""
    id: str = Field(description="Unique ID like REQ-001")
    type: Literal["Functional", "Non-Functional", "Constraint"] = Field(description="Requirement type")
    actor: str = Field(description="Primary user role involved")
    description: str = Field(description="Normalized requirement statement")
    priority: Literal["Must Have", "Should Have", "Could Have"] = Field(description="MoSCoW priority")


class UserStory(BaseModel):
    """A user story in standard format."""
    id: str = Field(description="Story ID like US-001")
    requirement_id: str = Field(description="Linked requirement ID")
    story: str = Field(description="As a <actor>, I want <action>, so that <benefit>")


class Module(BaseModel):
    """A bounded context/service module."""
    name: str = Field(description="Module name in PascalCase")
    description: str = Field(description="What this module handles")
    requirements: list[str] = Field(description="List of REQ IDs this module fulfills")
    responsibilities: list[str] = Field(description="Key actions")
    dependencies: list[str] = Field(default_factory=list, description="Other modules it depends on")


# ============================================================================
# COMPILER STATE - The Global Symbol Table
# ============================================================================

class CompilerState(TypedDict):
    """
    The global state schema that persists across all agent nodes.
    This is the 'Symbol Table' for our Intent Compiler.
    """
    # Stage 0: Input
    raw_intent: str
    
    # Stage 1: Analyst Output
    requirements: list[dict]
    user_stories: list[dict]
    analyst_summary: str
    
    # Stage 2: Architect Output
    modules: list[dict]
    architecture_diagram: str  # Mermaid system diagram
    architect_summary: str
    
    # Stage 3: Data Engineer Output
    er_diagram: str  # Mermaid ER diagram
    schema_entities: list[str]
    schema_valid: bool
    validation_attempts: int
    
    # Stage 4: Developer Output
    pseudo_code: dict  # module_name -> code
    
    # Pipeline control
    current_stage: int  # 0-4
    stage_approved: dict  # stage -> bool
    messages: Annotated[list, add_messages]
    error: str


def get_api_key():
    """Get API key from Streamlit secrets (cloud) or .env (local)."""
    # Try Streamlit secrets first (for cloud deployment)
    try:
        return st.secrets["GROQ_API_KEY"]
    except Exception:
        pass
    # Fall back to environment variable (for local development)
    return os.getenv("GROQ_API_KEY")


def get_llm(temperature: float = 0.7):
    """Initialize the Groq LLM with Llama 3.3."""
    api_key = get_api_key()
    if not api_key:
        st.error("⚠️ GROQ_API_KEY not found. Please set it in .env or Streamlit secrets.")
        st.stop()
    return ChatGroq(
        model="llama-3.3-70b-versatile",
        temperature=temperature,
        api_key=api_key
    )


# ============================================================================
# STAGE 1: ANALYST AGENT - Requirement Deconstruction
# ============================================================================

ANALYST_PROMPT = """You are an expert Business Analyst and Requirements Engineer.

CONTEXT: You are Stage 1 of the 'Intent Compiler'. Your role is to perform Lexical and Semantic Analysis on raw natural language from a non-technical user.

TASK: Deconstruct the input into a structured specification.

INSTRUCTIONS:
1. Entity Extraction: Identify all business nouns (e.g., 'User', 'Order', 'Payment')
2. Action Extraction: Identify all verbs acting on those entities
3. Ambiguity Resolution: If the user says "fast", define a specific NFR (e.g., "Response time < 200ms")
4. NFR Deduction: Infer Non-Functional Requirements:
   - Security: Does it handle payments? -> PCI-DSS
   - Healthcare: Is it medical? -> HIPAA
   - Scale: "thousands of users" -> High concurrency
5. User Story Generation: Convert each feature into "As a <actor>, I want <action>, so that <benefit>"

OUTPUT FORMAT - Return ONLY valid JSON:
{
    "summary": "One paragraph overview of the system requirements",
    "requirements": [
        {
            "id": "REQ-001",
            "type": "Functional|Non-Functional|Constraint",
            "actor": "User role",
            "description": "Normalized requirement",
            "priority": "Must Have|Should Have|Could Have"
        }
    ],
    "user_stories": [
        {
            "id": "US-001",
            "requirement_id": "REQ-001",
            "story": "As a <actor>, I want <action>, so that <benefit>"
        }
    ]
}"""


def analyst_agent(state: CompilerState) -> CompilerState:
    """
    Stage 1: The Analyst Agent performs requirement deconstruction.
    This is the 'Lexical Analysis' phase of our compiler.
    """
    llm = get_llm(temperature=0.5)
    
    messages = [
        SystemMessage(content=ANALYST_PROMPT),
        HumanMessage(content=f"Analyze this business requirement:\n\n{state['raw_intent']}")
    ]
    
    response = llm.invoke(messages)
    content = response.content
    
    try:
        # Extract JSON
        json_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', content)
        if json_match:
            data = json.loads(json_match.group(1))
        else:
            # Try parsing the whole response
            data = json.loads(content)
        
        return {
            **state,
            "requirements": data.get("requirements", []),
            "user_stories": data.get("user_stories", []),
            "analyst_summary": data.get("summary", ""),
            "current_stage": 1,
            "messages": [AIMessage(content=f"Analyst: Extracted {len(data.get('requirements', []))} requirements and {len(data.get('user_stories', []))} user stories")]
        }
    except json.JSONDecodeError:
        return {
            **state,
            "requirements": [],
            "user_stories": [],
            "analyst_summary": content,
            "current_stage": 1,
            "error": "Failed to parse analyst response as JSON",
            "messages": [AIMessage(content="Analyst: Generated analysis (raw format)")]
        }


# ============================================================================
# STAGE 2: ARCHITECT AGENT - Domain Decomposition
# ============================================================================

ARCHITECT_PROMPT = """You are a Principal Software Architect specializing in Domain-Driven Design (DDD).

CONTEXT: You are Stage 2 of the 'Intent Compiler'. You receive structured requirements from the Analyst.

TASK: Decompose requirements into Bounded Contexts (modules) and create a system architecture diagram.

INSTRUCTIONS:
1. Cluster Analysis: Group requirements based on shared Ubiquitous Language
2. Bounded Context Identification:
   - Synonym divergence: If "Order" means different things in different contexts, split them
   - Actor affinity: Group requirements by primary user role
3. Module Definition: Name each cluster with PascalCase (e.g., 'UserManagement', 'PaymentService')
4. Traceability: Map each REQ ID to its owning module
5. Visualization: Generate a Mermaid.js C4-style Container Diagram

OUTPUT FORMAT - Return ONLY valid JSON:
{
    "summary": "Overview of the system architecture",
    "modules": [
        {
            "name": "ModuleName",
            "description": "What this module handles",
            "requirements": ["REQ-001", "REQ-002"],
            "responsibilities": ["action1", "action2"],
            "dependencies": ["OtherModule"]
        }
    ],
    "architecture_diagram": "graph TD\\n    subgraph ModuleA[Module A]\\n        ServiceA[Service A]\\n    end\\n    subgraph ModuleB[Module B]\\n        ServiceB[Service B]\\n    end\\n    ServiceA -->|API Call| ServiceB"
}

DIAGRAM RULES:
- Use 'graph TD' for top-down layout
- Use 'subgraph Name[Display Name]' for modules
- Use '-->' for synchronous calls, '-.->' for async/events
- Label edges with interaction purpose: |verb phrase|"""


def architect_agent(state: CompilerState) -> CompilerState:
    """
    Stage 2: The Architect Agent performs domain decomposition.
    This is the 'Structural Analysis' phase.
    """
    llm = get_llm(temperature=0.6)
    
    requirements_json = json.dumps(state.get("requirements", []), indent=2)
    user_stories_json = json.dumps(state.get("user_stories", []), indent=2)
    
    messages = [
        SystemMessage(content=ARCHITECT_PROMPT),
        HumanMessage(content=f"""Decompose this system into modules:

REQUIREMENTS:
{requirements_json}

USER STORIES:
{user_stories_json}

Generate bounded contexts and a system architecture diagram.""")
    ]
    
    response = llm.invoke(messages)
    content = response.content
    
    try:
        json_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', content)
        if json_match:
            data = json.loads(json_match.group(1))
        else:
            data = json.loads(content)
        
        # Clean up the architecture diagram (handle escaped newlines)
        diagram = data.get("architecture_diagram", "")
        if diagram:
            diagram = diagram.replace("\\n", "\n")
        
        return {
            **state,
            "modules": data.get("modules", []),
            "architecture_diagram": diagram,
            "architect_summary": data.get("summary", ""),
            "current_stage": 2,
            "messages": [AIMessage(content=f"Architect: Identified {len(data.get('modules', []))} bounded contexts")]
        }
    except json.JSONDecodeError:
        return {
            **state,
            "modules": [],
            "architecture_diagram": "",
            "architect_summary": content,
            "current_stage": 2,
            "error": "Failed to parse architect response",
            "messages": [AIMessage(content="Architect: Generated analysis (raw format)")]
        }


# ============================================================================
# STAGE 3: DATA ENGINEER AGENT - Schema Blueprinting
# ============================================================================

DATA_ENGINEER_PROMPT = """You are a Senior Database Administrator obsessed with 3rd Normal Form (3NF) and data integrity.

CONTEXT: You are Stage 3 of the 'Intent Compiler'. You receive domain modules and requirements.

TASK: Create a normalized relational database schema as a Mermaid ER diagram.

3NF NORMALIZATION RULES:
1. Atomic Data: No comma-separated lists in columns. Create separate tables.
2. No Redundancy: Extract repeating groups into join tables.
3. Key Identification: Explicitly mark PK (Primary Key) and FK (Foreign Key)
4. M:N Relationships: Always create a join/associative table

MERMAID ER SYNTAX - FOLLOW EXACTLY:
```
erDiagram
    TABLE_NAME {
        int id PK
        string field_name
        int foreign_id FK
        timestamp created_at
        boolean is_active
    }
    TABLE_NAME ||--o{ OTHER_TABLE : relationship_verb
```

CARDINALITY SYMBOLS:
- ||--o{ = One-to-Many (one TABLE has many OTHER)
- ||--|| = One-to-One
- }o--o{ = Many-to-Many (create join table instead!)

DATA TYPES (use only these):
- int, string, text, boolean, timestamp, decimal, date

IMPORTANT:
- Each attribute on its own line: type name [PK|FK|UK]
- Start with 'erDiagram' on first line
- NO markdown code blocks in your output - just the raw Mermaid code
- Relationship format: TABLE1 ||--o{ TABLE2 : verb_phrase"""


def data_engineer_agent(state: CompilerState) -> CompilerState:
    """
    Stage 3: The Data Engineer Agent creates the database schema.
    This is the 'Memory Allocation' phase.
    """
    llm = get_llm(temperature=0.4)
    
    modules_json = json.dumps(state.get("modules", []), indent=2)
    requirements_json = json.dumps(state.get("requirements", []), indent=2)
    
    # Check if we're in a self-correction loop
    validation_attempts = state.get("validation_attempts", 0)
    previous_error = ""
    if validation_attempts > 0 and state.get("error"):
        previous_error = f"\n\nPREVIOUS ATTEMPT FAILED WITH ERROR:\n{state.get('error')}\nPlease fix the syntax and try again."
    
    messages = [
        SystemMessage(content=DATA_ENGINEER_PROMPT),
        HumanMessage(content=f"""Design a 3NF database schema for this system:

MODULES:
{modules_json}

REQUIREMENTS:
{requirements_json}
{previous_error}
Generate a complete Mermaid ER diagram. Return ONLY the erDiagram code, no markdown blocks.""")
    ]
    
    response = llm.invoke(messages)
    content = response.content.strip()
    
    # Extract ER diagram
    er_diagram = extract_er_diagram(content)
    
    # Validate syntax
    is_valid, error_msg = validate_mermaid_er(er_diagram)
    
    # Extract entity names for display
    entities = re.findall(r'^\s*(\w+)\s*\{', er_diagram, re.MULTILINE)
    
    return {
        **state,
        "er_diagram": er_diagram,
        "schema_entities": entities,
        "schema_valid": is_valid,
        "validation_attempts": validation_attempts + 1,
        "current_stage": 3,
        "error": "" if is_valid else error_msg,
        "messages": [AIMessage(content=f"Data Engineer: Created schema with {len(entities)} entities ({'valid' if is_valid else 'needs correction'})")]
    }


def extract_er_diagram(text: str) -> str:
    """Extract Mermaid ER diagram from LLM response."""
    # Remove markdown code blocks if present
    text = re.sub(r'```(?:mermaid)?\s*', '', text)
    text = re.sub(r'```\s*$', '', text)
    
    # Find erDiagram content
    if 'erDiagram' in text:
        match = re.search(r'(erDiagram[\s\S]*)', text)
        if match:
            return match.group(1).strip()
    
    return text.strip()


def validate_mermaid_er(code: str) -> tuple[bool, str]:
    """Validate Mermaid ER diagram syntax."""
    if not code.strip().startswith('erDiagram'):
        return False, "Diagram must start with 'erDiagram'"
    
    # Check for entities
    entities = re.findall(r'^\s*(\w+)\s*\{', code, re.MULTILINE)
    if not entities:
        return False, "No entities found. Use format: EntityName { ... }"
    
    # Check for unclosed braces
    open_braces = code.count('{')
    close_braces = code.count('}')
    if open_braces != close_braces:
        return False, f"Mismatched braces: {open_braces} open vs {close_braces} close"
    
    # Check for relationships
    relationships = re.findall(r'\w+\s+[\|\}o].*[\|\{o]\s+\w+\s*:', code)
    if not relationships and len(entities) > 1:
        return False, "No relationships defined between entities"
    
    return True, ""


# Self-correction router
def should_retry_schema(state: CompilerState) -> str:
    """Decide if we should retry schema generation."""
    if state.get("schema_valid", False):
        return "developer"
    if state.get("validation_attempts", 0) < 3:
        return "data_engineer"  # Loop back for self-correction
    return "developer"  # Give up after 3 attempts


# ============================================================================
# STAGE 4: LEAD DEVELOPER AGENT - Behavioral Logic Synthesis
# ============================================================================

DEVELOPER_PROMPT = """You are a Technical Lead who writes architectural pseudo-code.

CONTEXT: You are Stage 4 of the 'Intent Compiler'. You receive modules, schema, and requirements.

TASK: Generate Controller-Service-Repository (CSR) pseudo-code for each module.

ARCHITECTURE PATTERN - CSR:
1. Controller Layer: HTTP endpoints, request validation, response formatting
2. Service Layer: Business logic, orchestration, validation rules
3. Repository Layer: Data access using the schema from Stage 3

LOGIC PATTERN - Action-Condition-Result (ACR):
```
FUNCTION endpoint_name(inputs):
    ACTION: What this function accomplishes
    
    CONDITION: Check validation_1
        IF fails: RETURN error_response
    
    CONDITION: Check business_rule_1
        IF fails: RAISE BusinessError
    
    RESULT: Execute main logic
        step1 = Repository.operation()
        step2 = Service.process(step1)
        RETURN success_response(step2)
```

For each module, generate:
1. Controller endpoints (2-3 main endpoints)
2. Service functions (business logic)
3. Repository functions (data access)

Make the code detailed enough that a junior developer could implement it."""


def developer_agent(state: CompilerState) -> CompilerState:
    """
    Stage 4: The Lead Developer Agent generates pseudo-code.
    This is the 'Code Generation' phase.
    """
    llm = get_llm(temperature=0.6)
    
    modules_json = json.dumps(state.get("modules", []), indent=2)
    
    messages = [
        SystemMessage(content=DEVELOPER_PROMPT),
        HumanMessage(content=f"""Generate Controller-Service-Repository pseudo-code:

MODULES:
{modules_json}

DATABASE SCHEMA:
{state.get('er_diagram', 'Not available')}

USER STORIES:
{json.dumps(state.get('user_stories', []), indent=2)}

Generate practical pseudo-code for each module using the ACR pattern.""")
    ]
    
    response = llm.invoke(messages)
    
    return {
        **state,
        "pseudo_code": {"all_modules": response.content},
        "current_stage": 4,
        "messages": [AIMessage(content="Lead Developer: Generated CSR pseudo-code for all modules")]
    }


# ============================================================================
# LANGGRAPH: Build the Compilation Pipeline
# ============================================================================

def create_intent_compiler():
    """
    Create the LangGraph state machine for the Intent Compiler.
    
    Pipeline: START -> analyst -> architect -> data_engineer <--(loop)--> developer -> END
    
    Features:
    - Sequential 4-stage pipeline
    - Self-correction loop for schema validation
    - State persistence via MemorySaver
    """
    builder = StateGraph(CompilerState)
    
    # Add agent nodes
    builder.add_node("analyst", analyst_agent)
    builder.add_node("architect", architect_agent)
    builder.add_node("data_engineer", data_engineer_agent)
    builder.add_node("developer", developer_agent)
    
    # Define edges
    builder.add_edge(START, "analyst")
    builder.add_edge("analyst", "architect")
    builder.add_edge("architect", "data_engineer")
    
    # Self-correction loop for schema
    builder.add_conditional_edges(
        "data_engineer",
        should_retry_schema,
        {
            "data_engineer": "data_engineer",
            "developer": "developer"
        }
    )
    
    builder.add_edge("developer", END)
    
    # Compile with memory for state persistence
    memory = MemorySaver()
    return builder.compile(checkpointer=memory)


# Global compiler instance
intent_compiler = create_intent_compiler()


# ============================================================================
# STREAMLIT UI: Wizard-Style Sequential State Machine
# ============================================================================

def render_mermaid(code: str, key: str = None):
    """Render Mermaid diagram."""
    st.markdown(f"```mermaid\n{code}\n```")


def get_initial_state() -> CompilerState:
    """Create initial compiler state."""
    return {
        "raw_intent": "",
        "requirements": [],
        "user_stories": [],
        "analyst_summary": "",
        "modules": [],
        "architecture_diagram": "",
        "architect_summary": "",
        "er_diagram": "",
        "schema_entities": [],
        "schema_valid": False,
        "validation_attempts": 0,
        "pseudo_code": {},
        "current_stage": 0,
        "stage_approved": {},
        "messages": [],
        "error": ""
    }


def run_single_stage(stage_name: str, state: CompilerState, thread_id: str) -> CompilerState:
    """Run a single stage of the compiler."""
    config = {"configurable": {"thread_id": thread_id}}
    
    # Create a mini-graph for single stage execution
    if stage_name == "analyst":
        return analyst_agent(state)
    elif stage_name == "architect":
        return architect_agent(state)
    elif stage_name == "data_engineer":
        return data_engineer_agent(state)
    elif stage_name == "developer":
        return developer_agent(state)
    
    return state


def main():
    st.set_page_config(
        page_title="Intent Compiler",
        page_icon="🔧",
        layout="wide"
    )
    
    # Custom CSS
    st.markdown("""
    <style>
    .stage-header {
        padding: 10px 20px;
        border-radius: 10px;
        margin-bottom: 20px;
    }
    .stage-active { background: linear-gradient(90deg, #1a73e8, #4285f4); color: white; }
    .stage-complete { background: linear-gradient(90deg, #34a853, #4caf50); color: white; }
    .stage-pending { background: #f1f3f4; color: #5f6368; }
    </style>
    """, unsafe_allow_html=True)
    
    # Header
    st.title("🔧 Intent Compiler")
    st.markdown("**The Compiler for Human Intent** • Multi-Agent Architecture Synthesis")
    
    # Initialize session state
    if "compiler_state" not in st.session_state:
        st.session_state.compiler_state = get_initial_state()
    if "thread_id" not in st.session_state:
        st.session_state.thread_id = str(uuid.uuid4())
    
    state = st.session_state.compiler_state
    current_stage = state.get("current_stage", 0)
    
    # Stage indicator
    st.markdown("---")
    cols = st.columns(5)
    stages = [
        ("📝", "Input"),
        ("🔍", "Analyst"),
        ("🏗️", "Architect"),
        ("🗄️", "Data Eng"),
        ("💻", "Developer")
    ]
    
    for i, (icon, name) in enumerate(stages):
        with cols[i]:
            if i < current_stage:
                st.success(f"{icon} {name} ✓")
            elif i == current_stage:
                st.info(f"{icon} {name} ◀")
            else:
                st.markdown(f"{icon} {name}")
    
    st.markdown("---")
    
    # ==========================================================================
    # STAGE 0: INPUT
    # ==========================================================================
    if current_stage == 0:
        st.header("📝 Stage 0: Business Requirements Input")
        
        example = """Build an app like Uber but for dog walking services.

Dog owners can:
- Register their dogs with profiles (name, breed, size, special needs)
- Request walks by specifying time, duration, and location
- See nearby available walkers with ratings
- Track the walk in real-time on a map
- Pay through the app and tip walkers
- Rate and review walkers after the walk

Dog walkers can:
- Create a profile with experience and certifications
- Set their availability and service area
- Accept or decline walk requests
- Navigate to pickup locations
- Log walk activities (photos, notes)
- Receive payments and withdrawals

The system should send push notifications for walk updates and support both iOS and Android."""
        
        col1, col2 = st.columns([3, 1])
        with col2:
            if st.button("📋 Load Example", use_container_width=True):
                st.session_state.example_loaded = True
                st.rerun()
        
        default_text = example if st.session_state.get("example_loaded") else ""
        
        requirement = st.text_area(
            "Describe your application in plain English:",
            value=default_text,
            height=300,
            placeholder="Enter your high-level business requirements here..."
        )
        
        if st.button("▶️ Start Compilation", type="primary", use_container_width=True):
            if requirement.strip():
                st.session_state.compiler_state["raw_intent"] = requirement
                st.session_state.compiler_state["current_stage"] = 1
                
                with st.spinner("🔍 Analyst Agent analyzing requirements..."):
                    new_state = run_single_stage("analyst", st.session_state.compiler_state, st.session_state.thread_id)
                    st.session_state.compiler_state = new_state
                
                st.rerun()
            else:
                st.error("Please enter your business requirements.")
    
    # ==========================================================================
    # STAGE 1: ANALYST OUTPUT
    # ==========================================================================
    elif current_stage == 1:
        st.header("🔍 Stage 1: Requirement Deconstruction")
        st.info(f"**Analyst Summary:** {state.get('analyst_summary', 'N/A')}")
        
        # Requirements Table
        st.subheader("📋 Extracted Requirements")
        requirements = state.get("requirements", [])
        if requirements:
            for req in requirements:
                with st.expander(f"{req.get('id', 'REQ')} - {req.get('type', 'Unknown')} [{req.get('priority', 'N/A')}]", expanded=False):
                    st.markdown(f"**Actor:** {req.get('actor', 'N/A')}")
                    st.markdown(f"**Description:** {req.get('description', 'N/A')}")
        else:
            st.warning("No requirements extracted")
        
        # User Stories
        st.subheader("📖 User Stories")
        stories = state.get("user_stories", [])
        if stories:
            for story in stories:
                st.markdown(f"- **{story.get('id', 'US')}**: {story.get('story', 'N/A')}")
        
        # Approval buttons
        st.markdown("---")
        col1, col2, col3 = st.columns([1, 1, 3])
        with col1:
            if st.button("✅ Approve & Continue", type="primary", use_container_width=True):
                with st.spinner("🏗️ Architect Agent decomposing domain..."):
                    new_state = run_single_stage("architect", state, st.session_state.thread_id)
                    new_state["current_stage"] = 2
                    st.session_state.compiler_state = new_state
                st.rerun()
        with col2:
            if st.button("🔄 Re-analyze", use_container_width=True):
                with st.spinner("🔍 Re-analyzing..."):
                    state["current_stage"] = 0
                    new_state = run_single_stage("analyst", state, st.session_state.thread_id)
                    new_state["current_stage"] = 1
                    st.session_state.compiler_state = new_state
                st.rerun()
    
    # ==========================================================================
    # STAGE 2: ARCHITECT OUTPUT
    # ==========================================================================
    elif current_stage == 2:
        st.header("🏗️ Stage 2: Domain Decomposition")
        st.info(f"**Architect Summary:** {state.get('architect_summary', 'N/A')}")
        
        # Modules
        st.subheader("🧩 Bounded Contexts / Modules")
        modules = state.get("modules", [])
        if modules:
            cols = st.columns(min(len(modules), 3))
            for i, module in enumerate(modules):
                with cols[i % 3]:
                    with st.container(border=True):
                        st.markdown(f"### {module.get('name', 'Module')}")
                        st.markdown(f"*{module.get('description', '')}*")
                        st.markdown("**Requirements:** " + ", ".join(module.get("requirements", [])))
                        st.markdown("**Responsibilities:**")
                        for resp in module.get("responsibilities", []):
                            st.markdown(f"- {resp}")
                        deps = module.get("dependencies", [])
                        if deps:
                            st.markdown(f"**Depends on:** {', '.join(deps)}")
        
        # Architecture Diagram
        st.subheader("📊 System Architecture Diagram")
        arch_diagram = state.get("architecture_diagram", "")
        if arch_diagram:
            with st.expander("View Mermaid Code", expanded=False):
                st.code(arch_diagram, language="text")
            render_mermaid(arch_diagram)
        else:
            st.warning("No architecture diagram generated")
        
        # Approval
        st.markdown("---")
        col1, col2, col3 = st.columns([1, 1, 3])
        with col1:
            if st.button("✅ Approve & Continue", type="primary", use_container_width=True):
                with st.spinner("🗄️ Data Engineer designing schema..."):
                    new_state = run_single_stage("data_engineer", state, st.session_state.thread_id)
                    new_state["current_stage"] = 3
                    st.session_state.compiler_state = new_state
                st.rerun()
        with col2:
            if st.button("🔄 Re-architect", use_container_width=True):
                with st.spinner("🏗️ Re-architecting..."):
                    new_state = run_single_stage("architect", state, st.session_state.thread_id)
                    new_state["current_stage"] = 2
                    st.session_state.compiler_state = new_state
                st.rerun()
    
    # ==========================================================================
    # STAGE 3: DATA ENGINEER OUTPUT
    # ==========================================================================
    elif current_stage == 3:
        st.header("🗄️ Stage 3: Schema Blueprinting")
        
        # Validation status
        if state.get("schema_valid"):
            st.success(f"✅ Schema validated successfully ({len(state.get('schema_entities', []))} entities)")
        else:
            attempts = state.get("validation_attempts", 0)
            st.warning(f"⚠️ Schema validation failed (attempt {attempts}/3): {state.get('error', 'Unknown error')}")
        
        # ER Diagram
        st.subheader("📊 Entity-Relationship Diagram")
        er_diagram = state.get("er_diagram", "")
        if er_diagram:
            with st.expander("View Mermaid Code", expanded=False):
                st.code(er_diagram, language="text")
            render_mermaid(er_diagram)
        
        # Entities list
        entities = state.get("schema_entities", [])
        if entities:
            st.markdown(f"**Entities:** {', '.join(entities)}")
        
        # Approval
        st.markdown("---")
        col1, col2, col3 = st.columns([1, 1, 3])
        with col1:
            if st.button("✅ Approve & Continue", type="primary", use_container_width=True):
                with st.spinner("💻 Lead Developer generating pseudo-code..."):
                    new_state = run_single_stage("developer", state, st.session_state.thread_id)
                    new_state["current_stage"] = 4
                    st.session_state.compiler_state = new_state
                st.rerun()
        with col2:
            if st.button("🔄 Regenerate Schema", use_container_width=True):
                state["validation_attempts"] = 0
                with st.spinner("🗄️ Regenerating schema..."):
                    new_state = run_single_stage("data_engineer", state, st.session_state.thread_id)
                    new_state["current_stage"] = 3
                    st.session_state.compiler_state = new_state
                st.rerun()
    
    # ==========================================================================
    # STAGE 4: DEVELOPER OUTPUT
    # ==========================================================================
    elif current_stage == 4:
        st.header("💻 Stage 4: Behavioral Logic Synthesis")
        st.success("✅ Compilation Complete!")
        
        # Pseudo-code
        st.subheader("📝 Controller-Service-Repository Pseudo-code")
        pseudo_code = state.get("pseudo_code", {})
        if pseudo_code:
            for module_name, code in pseudo_code.items():
                st.markdown(code)
        
        # Export
        st.markdown("---")
        st.subheader("📥 Export Technical Specifications")
        
        export_data = f"""# Intent Compiler Output
## Generated by Multi-Agent Architecture Synthesis

---

## Business Requirement
{state.get('raw_intent', 'N/A')}

---

## Stage 1: Requirements Analysis
### Summary
{state.get('analyst_summary', 'N/A')}

### Requirements
{json.dumps(state.get('requirements', []), indent=2)}

### User Stories
{json.dumps(state.get('user_stories', []), indent=2)}

---

## Stage 2: Architecture
### Summary
{state.get('architect_summary', 'N/A')}

### Modules
{json.dumps(state.get('modules', []), indent=2)}

### System Diagram
```mermaid
{state.get('architecture_diagram', 'N/A')}
```

---

## Stage 3: Database Schema
### ER Diagram
```mermaid
{state.get('er_diagram', 'N/A')}
```

---

## Stage 4: Pseudo-code
{pseudo_code.get('all_modules', 'N/A')}
"""
        
        col1, col2 = st.columns(2)
        with col1:
            st.download_button(
                "📄 Download Full Specification",
                data=export_data,
                file_name="intent_compiler_output.md",
                mime="text/markdown",
                use_container_width=True
            )
        with col2:
            if st.button("🔄 Start New Compilation", use_container_width=True):
                st.session_state.compiler_state = get_initial_state()
                st.session_state.thread_id = str(uuid.uuid4())
                st.rerun()
    
    # Sidebar: Pipeline info
    with st.sidebar:
        st.header("📊 Compiler Status")
        st.markdown(f"**Thread ID:** `{st.session_state.thread_id[:8]}...`")
        st.markdown(f"**Current Stage:** {current_stage}/4")
        
        if state.get("messages"):
            st.markdown("### Agent Log")
            for msg in state.get("messages", [])[-5:]:
                if hasattr(msg, 'content'):
                    st.markdown(f"• {msg.content}")
        
        st.markdown("---")
        st.markdown("### Pipeline Architecture")
        st.code("""
START
  ↓
[Analyst] → Requirements
  ↓
[Architect] → Modules
  ↓
[Data Engineer] ←┐ Schema
  ↓              │ (self-correction)
  └──────────────┘
  ↓
[Developer] → Pseudo-code
  ↓
END
""", language="text")


if __name__ == "__main__":
    main()
