# GABRIEL LINERO
(213) 774-1818 | Los Angeles, CA | linero@usc.edu | linkedin.com/in/glinerosuarez | github.com/glinerosuarez

## Summary
AI Engineer with experience building LLM orchestration, RAG, evaluation, and data pipelines on GCP and AWS. Hands-on with PyTorch, LangChain, Spark, anomaly detection, and production ML observability.

## Education
**University of Southern California** *January 2026-December 2027*
<br>Master of Science in Computer Science *3.67/4.0 GPA*
<br>Coursework: *Operating Systems, Agentic Information Retrieval, Programming Systems Design (C++, Java), Analysis of Algorithms, Computer Networks, Deep Learning.*
<br>Clubs and Associations: *Director of the Society of Hispanic Professional Engineers (SHPE) at USC*

## Work Experience
**AI Engineer Intern | Impatico** May 2026 - Present<br>
**Technologies**: Python, PyTorch, LangChain, RAG, OCR, VLMs, Phoenix, MLFlow, OpenTelemetry, SQL, GCP, Docker<br>
*(Los Angeles, CA)*<br>
- Built an agentic document extraction pipeline to ingest ESG data from more than 1000 company reports, using a LangChain LLM orchestrator hosted on Google Agent Platform, fine-tuned vision-language models (VLMs), OCR models, and PyTorch-based deep learning workflows.
- Designed and deployed our evals approach, which included building eval datasets, using Phoenix to instrument agent calls with OpenTelemetry, computing metrics, and running experiments across versions to improve visibility into agent performance and make the system more truthful, increasing precision from 50% with our initial zero-shot approach to 80% with a RAG-based system.

**Software Engineer | Baker Hughes** October 2024 - August 2025<br>
**Technologies**: Python, SQL, Apache Spark, Airflow, AWS, LangChain, MCP, Docker, Kubernetes, OpenSearch<br>
*(Colombia-Remote)*<br>
- Integrated Amazon Bedrock and SageMaker to build a conversational "Chat with your Data" interface, significantly improving data accessibility for Leucipa SaaS users.
- Implemented Model Context Protocol (MCP) to provide LLMs with tool-calling capabilities, enabling the model to dynamically query tenant-specific data from our databases and improving retrieval and traceability.
- Built an anomaly detection pipeline based on the WAP architecture to improve data quality for IoT reads, catching 95% of incorrect records before they appeared in the UI.

**Software Engineer | American Chemical Society** February 2023 - October 2024<br>
**Technologies**: Python, Java, SQL, Apache Spark, Airflow, AWS (EMR, S3), Docker<br>
*(Colombia-Remote)*<br>
- Delivered the production load of ~51M gene-sequence documents from >60M source records through an Airflow, Spark on EMR, and S3 pipeline with zero load discrepancies, and cut batch runtime from 24 hours to under 1 hour, saving $10,000/mo on EMR.
- Re-architected an extract stage that exhausted a 125 GiB disk at 24% of the largest corpus into a manifest-driven chunked pipeline with dynamic task mapping, avoiding ~13 EMR cluster-hours of rework.
- Fixed a 1,440-vCPU EMR cluster running 86% idle with capacity-based partition sizing, and added layered S3 retries that cut failures from 628 of 1,022 genomes to zero.

## Skills
**Programming**: Python, Java, C++, SQL<br>
**ML / AI**: PyTorch, Transformers, Hugging Face, LangChain, RAG, OCR, LayoutLM, vision-language models (VLMs), LLM evaluation<br>
**Data / Platform**: Apache Spark, Airflow, AWS, GCP, Supabase, MarkLogic, NoSQL<br>
**Infrastructure / Tools**: Docker, Kubernetes, OpenSearch, Phoenix, OpenTelemetry, MCP, Git, CI/CD, Jira<br>
**Specializations**: Agentic workflows, anomaly detection, data quality, LLM observability, tool-calling systems, Agile development
