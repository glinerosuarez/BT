# GABRIEL LINERO
(213) 774-1818 | Los Angeles, CA | linero@usc.edu | linkedin.com/in/glinerosuarez | github.com/glinerosuarez

## Summary
Data Engineer building large-scale batch pipelines on AWS and GCP, from 51M-document genomic loads to 1 TB/day financial reporting; cut pipeline runtimes by over 90% and query latency by 10x.

## Education
**University of Southern California** *August 2025 - May 2027*
<br>Master of Science in Computer Science *3.67/4.0 GPA*
<br>Clubs and Associations: *Director of SHPE at USC*

## Work Experience
**Data & AI Engineer | Impatico (Los Angeles, CA)** May 2026 - Present<br>
- Built an agentic document extraction pipeline turning 1,000+ unstructured ESG reports into structured datasets with OCR, fine-tuned vision-language models (VLMs), and RAG, raising extraction precision from 50% to 80%.

**Lead Software Engineer | Baker Hughes (Remote)** October 2024 - August 2025<br>
- Built a write-audit-publish (WAP) anomaly detection pipeline that kept erroneous IoT reads out of production.
- Built a "Chat with your Data" interface on Amazon Bedrock and SageMaker, using Model Context Protocol (MCP) tools to let LLMs query tenant-specific data for Leucipa SaaS users.

**Senior Software Engineer | American Chemical Society (Remote)** February 2023 - October 2024<br>
- Delivered the production load of about 51M gene-sequence documents from more than 60M source records through an Airflow, Spark on EMR, and S3 pipeline with zero load discrepancies, and optimized its Spark jobs from almost a day to under an hour, reducing AWS EMR bills by $9,000 a month.
- Re-architected an extract stage that exhausted a 125 GiB disk at 24% of the largest corpus into a manifest-driven chunked pipeline (crc32 hash partitioning, streaming S3 multipart uploads, Airflow dynamic task mapping), enabling chunk-level resume that avoided about 13 EMR cluster-hours of rework.
- Fixed a 1,440-vCPU EMR cluster running 86% idle with capacity-based partition sizing, and added layered S3 retries that cut failures from 628 of 1,022 genomes to zero.

**Senior Software Engineer | SoFi (Remote)** February 2022 - February 2023<br>
- Rebuilt the daily transaction reporting system on AWS, Snowflake, dbt, and Airflow, speeding worst-case processing 10x for a workflow turning 1 TB of data into 2,000+ reports daily.

**Software Engineer | Uptake (Remote)** February 2021 - February 2022<br>
- Led the migration of high-volume tables and their ingestion pipelines from AWS Athena to Delta Lake format on Apache Spark/Databricks, resulting in a 10x decrease in query latency and $100,000 in annualized cost savings.
- Built the core data platform from scratch, with ETL pipelines ingesting 10+ GB of daily IoT telemetry from 20,000+ vehicles to feed all predictive maintenance ML workloads.

## Skills
**Programming**: Python, SQL, Java, C++, Go<br>
**Data Platforms**: Apache Spark (PySpark), Snowflake, Databricks, Delta Lake, PostgreSQL, Oracle Database, NoSQL<br>
**Cloud & Infrastructure**: AWS (EMR, S3, ECS, MWAA, EC2, Lambda), GCP, Docker, Kubernetes, Terraform, Linux, CI/CD<br>
**Tools**: Apache Airflow, Apache Kafka, Apache Arrow, dbt, LangChain, MCP, OpenTelemetry, Phoenix, OpenSearch, Git, Jira<br>
**Specializations**: Distributed data pipelines, batch & stream processing, data modeling, RAG, WAP data quality, Agile
