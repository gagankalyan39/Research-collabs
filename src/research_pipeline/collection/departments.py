"""Department taxonomy and search topics matching Chanakya University research areas."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DepartmentSpec:
    """Research area definition for seed corpus collection and synthetic campus activity."""

    code: str
    name: str
    openalex_queries: tuple[str, ...]
    arxiv_queries: tuple[str, ...]
    topics: tuple[str, ...]
    collections: tuple[str, ...]


CHANAKYA_DEPARTMENTS: tuple[DepartmentSpec, ...] = (
    DepartmentSpec(
        code="CSE",
        name="Computer Science & AI",
        openalex_queries=(
            "large language models reasoning retrieval",
            "vision transformer multimodal representation learning",
            "reinforcement learning foundation models",
        ),
        arxiv_queries=(
            "cat:cs.AI AND (transformer OR reasoning OR agent)",
            "cat:cs.CL AND (retrieval augmented generation OR language model)",
        ),
        topics=(
            "large language models",
            "retrieval-augmented generation",
            "multimodal transformers",
            "agentic workflows",
            "neural reasoning",
        ),
        collections=("LLM Foundations", "AI Reading Group", "Thesis Literature"),
    ),
    DepartmentSpec(
        code="DMW",
        name="Data Mining & Warehousing",
        openalex_queries=(
            "vector database indexing nearest neighbor HNSW",
            "record linkage entity resolution deduplication",
            "graph mining PageRank community detection association rules",
        ),
        arxiv_queries=(
            "cat:cs.DB AND (vector OR indexing OR lakehouse OR query)",
            "cat:cs.IR AND (dense retrieval OR recommendation OR ranking)",
        ),
        topics=(
            "vector databases",
            "entity resolution",
            "graph mining",
            "collaborative filtering",
            "minhash deduplication",
        ),
        collections=("DMW Mini-Project", "Indexing & Search", "Recommender Benchmarks"),
    ),
    DepartmentSpec(
        code="CYB",
        name="Cybersecurity & Distributed Systems",
        openalex_queries=(
            "differential privacy federated learning security",
            "network intrusion anomaly detection machine learning",
            "byzantine fault tolerance consensus distributed",
        ),
        arxiv_queries=(
            "cat:cs.CR AND (privacy OR anomaly detection OR authentication)",
            "cat:cs.DC AND (consensus OR fault tolerance OR distributed)",
        ),
        topics=(
            "differential privacy",
            "anomaly detection",
            "federated learning",
            "distributed consensus",
            "zero-trust security",
        ),
        collections=("Privacy & Crypto", "Distributed Systems Core", "Security Alerts"),
    ),
    DepartmentSpec(
        code="ROB",
        name="Robotics & Autonomous Systems",
        openalex_queries=(
            "simultaneous localization mapping SLAM autonomous",
            "robotic manipulation policy learning control",
            "multi-robot path planning navigation",
        ),
        arxiv_queries=(
            "cat:cs.RO AND (SLAM OR manipulation OR navigation)",
            "cat:cs.SY AND (autonomous control OR state estimation)",
        ),
        topics=(
            "autonomous drone slam",
            "robotic manipulation",
            "path planning",
            "sensor fusion",
            "sim-to-real control",
        ),
        collections=("Robotics Lab Papers", "SLAM & Perception", "Control Theory"),
    ),
    DepartmentSpec(
        code="ECE",
        name="Electronics, Edge & IoT",
        openalex_queries=(
            "edge computing neural accelerator quantization",
            "wireless sensor networks internet of things energy",
            "biomedical signal processing EEG ECG classification",
        ),
        arxiv_queries=(
            "cat:eess.SP AND (signal processing OR wireless OR biomedical)",
            "cat:cs.AR AND (accelerator OR quantization OR FPGA)",
        ),
        topics=(
            "edge AI accelerators",
            "model quantization",
            "IoT sensor networks",
            "biomedical signals",
            "wireless communications",
        ),
        collections=("Edge Hardware", "IoT Sensing", "Signal Processing"),
    ),
    DepartmentSpec(
        code="BIO",
        name="Bioinformatics & Biotechnology",
        openalex_queries=(
            "protein structure prediction deep learning",
            "single cell RNA sequencing clustering representation",
            "molecular graph generation drug discovery",
        ),
        arxiv_queries=(
            "cat:q-bio.BM AND (protein OR molecular OR docking)",
            "cat:q-bio.QM AND (genomics OR single cell OR pathway)",
        ),
        topics=(
            "protein folding",
            "single-cell genomics",
            "molecular graphs",
            "drug discovery",
            "computational biology",
        ),
        collections=("Computational Biology", "Genomics Pipelines", "Molecular AI"),
    ),
    DepartmentSpec(
        code="PHY",
        name="Computational Physics & Mathematics",
        openalex_queries=(
            "physics informed neural networks differential equations",
            "quantum error correction fault tolerant computing",
            "stochastic convex optimization convergence",
        ),
        arxiv_queries=(
            "cat:physics.comp-ph AND (neural OR simulation OR fluid)",
            "cat:quant-ph AND (quantum error correction OR variational)",
        ),
        topics=(
            "physics-informed ML",
            "quantum computing",
            "convex optimization",
            "numerical simulation",
            "partial differential equations",
        ),
        collections=("Scientific ML", "Quantum Algorithms", "Optimization Theory"),
    ),
    DepartmentSpec(
        code="ECO",
        name="FinTech & Quantitative Economics",
        openalex_queries=(
            "financial fraud detection graph machine learning",
            "causal inference econometrics treatment effect",
            "algorithmic forecasting time series portfolio optimization",
        ),
        arxiv_queries=(
            "cat:q-fin.GN AND (forecasting OR risk OR portfolio)",
            "cat:econ.EM AND (causal OR inference OR econometrics)",
        ),
        topics=(
            "causal inference",
            "financial fraud detection",
            "time-series forecasting",
            "credit risk modeling",
            "market microstructure",
        ),
        collections=("Causal Econometrics", "Risk & Fraud Analytics", "Quant Finance"),
    ),
)

DEPT_BY_CODE: dict[str, DepartmentSpec] = {dept.code: dept for dept in CHANAKYA_DEPARTMENTS}
