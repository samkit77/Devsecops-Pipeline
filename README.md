# DevSecOps pipeline

This project pairs a Retrieval-Augmented Generation (RAG) application with a GitOps delivery pipeline on AWS. Each release is traceable from a Git commit to a container running on Amazon EKS. Application metrics show how often chat requests succeed and how long users wait for an answer.

## The AI workload

Users upload a PDF, DOCX, or TXT file and ask questions about its contents. The FastAPI application splits the document into passages and stores their text and OpenAI embeddings in Amazon RDS for PostgreSQL. For each question, pgvector retrieves relevant passages and OpenAI generates a document-grounded answer. The application pod connects to RDS using a Kubernetes Secret, so indexed documents survive pod replacements.

## Delivery and operations

| Capability | Implementation |
| --- | --- |
| Continuous integration | GitHub Actions runs pytest on pull requests and pushes to `main`. |
| Security scanning | Gitleaks checks for exposed secrets. OWASP Dependency-Check blocks builds on findings with a CVSS score of 7 or higher. Trivy reports fixable high and critical vulnerabilities in the Docker image. |
| Container delivery | After a successful build on `main`, the pipeline publishes the image to private Amazon ECR and records its commit SHA tag in the Kubernetes Deployment. |
| GitOps on Kubernetes | Argo CD reconciles the manifests in Git with the EKS cluster. A change to the image tag triggers a rollout, and self-healing corrects configuration drift. |
| Monitoring | Prometheus scrapes the application's metrics. A Grafana dashboard shows successful and failed chat requests and the five-minute average response time for successful answers. |

[CI workflow](.github/workflows/ci.yml) · [Kubernetes manifests](k8s/) · [Argo CD application](argocd/application.yaml) · [Monitoring configuration](argocd/monitoring.yaml)
