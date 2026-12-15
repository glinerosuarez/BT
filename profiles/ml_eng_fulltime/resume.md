# GABRIEL LINERO
(213) 774-1818 | Los Angeles, CA | linero@usc.edu | linkedin.com/in/glinerosuarez | github.com/glinerosuarez

## Summary
AI Engineer with experience building production LLM orchestration, RAG architectures, evaluation infrastructure, and distributed data systems on GCP and AWS. Hands-on with PyTorch, LangChain, vision-language models (VLMs), Phoenix, OpenTelemetry, and Apache Spark, with a track record of increasing model precision from 50% to 80% and reducing pipeline latency.

## Education
**University of Southern California** *August 2025 - May 2027*
<br>Master of Science in Computer Science *3.67/4.0 GPA*
<br>Coursework: *Deep Learning, Analysis of Algorithms, Computer Networks, Programming Systems Design (C++, Java).*
<br>Clubs and Associations: *Director of SHPE at USC; 1st Place Winner, Techstars Startup Weekend (SWUSC)*

## Work Experience
**AI Engineer | Impatico** May 2026 - Present<br>
**Technologies**: Python, PyTorch, LangChain, RAG, OCR, VLMs, Phoenix, OpenTelemetry, SQL, GCP, Docker<br>
*(Los Angeles, CA)*<br>
- Built an automated document extraction pipeline ingesting operational data from more than 1,000 corporate reports, coordinating LangChain LLM orchestration, fine-tuned vision-language models (VLMs), and PyTorch inference workflows.
- Designed and deployed evaluation infrastructure using Phoenix and OpenTelemetry to trace agent calls, benchmark models across versions, and enforce deterministic validation, increasing extraction precision from 50% to 80%.

**Software Engineer | Baker Hughes** October 2024 - August 2025<br>
**Technologies**: Python, SQL, Apache Spark, Airflow, AWS, Bedrock, SageMaker, MCP, Docker, Kubernetes, OpenSearch<br>
*(Remote)*<br>
- Integrated Amazon Bedrock and SageMaker to build a conversational data interface for Leucipa SaaS, enabling natural language querying over complex operational data stores.
- Implemented Model Context Protocol (MCP) to provide LLMs with structured tool-calling capabilities across tenant-specific databases, improving auditability and context retrieval.
- Built an industrial IoT anomaly detection and validation staging pipeline, catching 95% of invalid sensor records and schema drifts upstream before UI presentation.

**Software Engineer | American Chemical Society** February 2022 - October 2024<br>
**Technologies**: Python, Java, SQL, Apache Spark, Apache Arrow, Airflow, AWS EMR, Docker, PostgreSQL<br>
*(Remote)*<br>
- Delivered the production load of about 51M gene-sequence documents from more than 60M source records through an Airflow, Spark on EMR, and S3 pipeline with zero load discrepancies, and optimized its Spark jobs from almost a day to under an hour, reducing AWS EMR bills by $9,000 a month.
- Re-architected an extract stage that exhausted a 125 GiB disk at 24% of the largest corpus into a manifest-driven chunked pipeline (crc32 hash partitioning, streaming S3 multipart uploads, Airflow dynamic task mapping), enabling chunk-level resume that avoided about 13 EMR cluster-hours of rework.
- Fixed a 1,440-vCPU EMR cluster running 86% idle with capacity-based partition sizing, and added layered S3 retries that cut failures from 628 of 1,022 genomes to zero.

## Skills
**Programming**: Python, Java, C++, SQL<br>
**ML / AI**: PyTorch, Transformers, Hugging Face, LangChain, RAG, OCR, Vision-Language Models (VLMs), Model Evaluation<br>
**Data / Platform**: Apache Spark, Apache Airflow, AWS, GCP, PostgreSQL, Supabase, MarkLogic, NoSQL<br>
**Infrastructure / Tools**: Docker, Kubernetes, OpenSearch, Phoenix, OpenTelemetry, Model Context Protocol (MCP), Git, CI/CD<br>
**Specializations**: Agentic workflows, LLM observability, tool-calling systems, anomaly detection, data quality, Agile
