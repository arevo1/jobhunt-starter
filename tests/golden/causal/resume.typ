#set document(title: "Anubhab Bose - Resume", author: "Anubhab Bose")
#set page(paper: "a4", margin: (x: 1.6cm, top: 1.3cm, bottom: 1.3cm))
#set text(font: "Source Sans 3", size: 10pt, lang: "en", hyphenate: false)
#set par(justify: false, leading: 0.5em, spacing: 0.5em)
#let accent = rgb("#215868")
#set list(marker: text(fill: accent)[•], indent: 0.15em, body-indent: 0.5em, spacing: 0.42em)
#show link: set text(fill: accent)
#let section(title) = block(above: 0.85em, below: 0.45em, width: 100%, sticky: true, stroke: (bottom: 0.6pt + accent), inset: (bottom: 2.5pt), text(size: 10.5pt, weight: "bold", fill: accent, tracking: 0.06em, upper(title)))
#let role(left, right) = block(above: 0.8em, below: 0.4em, sticky: true, grid(columns: (1fr, auto), column-gutter: 1em, text(weight: "bold", left), text(weight: "bold", fill: accent, right)))
#let proj(title) = block(above: 0.6em, below: 0.32em, sticky: true, text(weight: "bold", fill: rgb("#1B3E50"), title))

#align(center)[
  #text(size: 21pt, weight: "bold", fill: accent)[Anubhab Bose] \
  #v(-0.2em)#text(size: 9.5pt)[bose.anubhabnitdgp\@gmail.com #h(0.5em)|#h(0.5em) +91-8918859804 #h(0.5em)|#h(0.5em) #link("https://www.linkedin.com/in/anubhab-bose-592222191/")[LinkedIn]]
]
#section[Profile Summary]
- Data science professional with proven expertise in designing, developing, and deploying scalable machine learning solutions and automated insight pipelines that drive measurable business impact across commercial, customer, and product analytics.
- Skilled in transforming complex datasets into actionable insights by advanced statistical modeling (regression, classification, hypothesis testing), predictive analytics, transformer-based semantic feature engineering, and AI-based optimization frameworks.
- Adept at building automated data pipelines, implementing robust MLOps frameworks, and accelerating deployment of production ML and GenAI solutions multi-cloud environments.
- Success in leading cross-functional teams across business, product, and engineering, mentoring junior data scientists, and aligning analytical outputs with strategic business objectives.
- Proficient in leveraging deep learning, recommendation systems & ensemble modeling to enhance decision intelligence and personalization strategies.
- Strong communicator with a data-driven mindset—bridging business strategy & technical execution to enable evidence-based decision-making & enterprise growth.
#section[Core Competencies]
#block(breakable: false, grid(columns: (1fr, 1fr), column-gutter: 1.2em, [- #strong[Causal Inference] & Experimentation (A\/B Testing)
- Experimentation & A\/B Testing
- Cross-Functional Collaboration
- Advanced Predictive Modeling & Machine Learning], [- GenAI Agents, LLM Workflows & Recommendation Systems
- Statistical Analysis & Hypothesis Testing
- Transformer Embeddings & Semantic Feature Engineering
- Data Engineering & Pipeline Automation]))
#section[Work Experience]
#role([Chryselys, Hyderabad | Senior Data Scientist], [January 2026 – Present])
#proj[Campaign Impact Measurement Platform (Test-Control Lift Analytics)]
- Built a FastAPI analytics backend for HCP campaign impact measurement, orchestrating CSV ingestion, segment filters, matched-control construction, pre\/post aggregation, statistical testing, #strong[lift\/uplift] #strong[causal-inference] workflows, and audit persistence.
- Implemented statistically guarded #strong[causal-inference] test-control #strong[lift analysis] with paired t-test, Wilcoxon, Welch, and Mann-Whitney fallbacks, plus bootstrap\/analytic confidence intervals, power flags, and zero-inflation caveats for interpretable conclusions.
- Developed propensity-score and nearest-neighbor matching with exact-match constraints, calipers, treatment rules, and SMD balance diagnostics to enable credible #strong[causal attribution] under weak or missing control cohorts.
#proj[Marketing Mix Modeling & Agentic Budget Optimization Platform (Pharma Commercial Analytics)]
- Owned end-to-end #strong[media mix modeling] backend architecture in Python, Kedro, Pandas, and Statsmodels-engineering time-series adstock, saturation, and lag transformations within a regression-based MMM framework to deliver channel-level ROI, mROI, and #strong[incremental revenue] attribution for pharma commercial clients.
- Designed and deployed constrained budget optimization services using SciPy, producing scenario-based channel allocation recommendations under multi-constraint business rules with short- vs. long-term coefficient diagnostics.
- Architected modular analytics APIs and backend data contracts exposing model diagnostics, attribution outputs, variable selection, and impact\/ROI\/mROI review outputs; partnered with frontend and product engineering teams to integrate insights into a stakeholder-facing application.
- Developed a production-grade agentic GenAI analytics layer (FastAPI, LangGraph, AWS Bedrock Claude) with LLM prompt engineering that converts natural-language queries from business and product stakeholders into deterministic function calls across ROI, spend, and investment-recommendation workflows—with guardrails, clarification handling, and observability\/audit logging for response traceability and quality review.
#role([ZS Associates, Pune | Decision Analytics Associate Consultant – Data Science & AI], [July 2023 – Dec 2025])
#proj[Marketing Mix Modeling (MMM) MLOps Pipeline]
- Scaled #strong[media mix modeling] pipeline for 3 brand–geography combinations enabling 20+ scenario simulations.
- Guided 2 juniors on modular design and MLflow tracking, reducing rework by 20%.
- Collaborated with 10+ stakeholders to accelerate adoption and execution.
#proj[Predictive Content Personalization (Email)]
- Built Random Forest and Gradient Boosting (LightGBM\/XGBoost) ensemble models improving customer engagement by 8% across targeted segments.
- Designed and executed A\/B testing and hypothesis-testing experiments, delivering 12% conversion lift and 10% ROI improvement through targeted personalization.
#proj[Omnichannel Orchestration (Next Best Action)]
- Delivered a Neural Network (CNN) + Genetic Algorithm engine with a regression-based sequence evaluation layer on continuous sales targets, driving a 10–15% sales uplift.
- Mentored 2 juniors and led project execution end-to-end, ensuring timely delivery.
- Acted as primary client lead for implementation and alignment.
#proj[Clinical Trial Success Prediction]
- Developed an end-to-end clinical-trial %PTS prediction POC leveraging transformer-based embedding models (BioBERT via Hugging Face + PyTorch) and PCA-reduced vector representations of clinical trial text, integrated with LightGBM for downstream classification.
#proj[Achievements]
- Participated in the ZS Campus Beats Case Study Challenge by ZS Associates; ranked among the Top 150 teams nationwide (2022).
- Promoted from Decision Analytics Associate to Associate Consultant (Dec 2025).
- Among Top 20 finalists in semesterly Advanced Data Science Hackathon conducted to drive competency and innovation in Data Science.
#section[Technical Skills]
#block(breakable: false, grid(columns: (2.6cm, 1fr), column-gutter: 0.6em, row-gutter: 0.45em, [#strong[Algorithms:]], [#strong[Causal Inference (PSM, Test-Control)], Regression, Random Forest, Gradient Boosting (LightGBM\/XGBoost), Neural Networks (CNN), Transformer Embeddings, Semantic Similarity], [#strong[Programming:]], [Python, C++, SQL, R], [#strong[Data Engg:]], [Pandas, Hive, PySpark, SciPy, Statsmodels, Kedro], [#strong[ML:]], [Scikit-learn, TensorFlow, Keras, LightGBM, XG Boost, PyTorch, Hugging Face Transformers], [#strong[GenAI \/ Agents:]], [FastAPI, LangGraph, AWS Bedrock (Claude), Prompt Engineering], [#strong[Cloud\/MLOps:]], [Amazon EMR, EC2, SageMaker, S3, MLflow], [#strong[Other:]], [Git, Databricks, Optuna], [#strong[Tools:]], [MS Excel, MS Word]))
#section[Education & Certifications]
- National Institute of Technology (NIT), Durgapur, Bachelor of Technology, 2023
- Fundamentals of Building AI Agents from IBM, 2025
- Dataiku Certifications: Core Designer, Advanced Designer, ML Practitioner, MLOps Practitioner, 2026
- MLOps with AWS – Bootcamp: Zero to Hero Series, Manifold AI Learning, 2026
#section[Position of Responsibility]
#proj[Training and Placement Coordinator, NIT Durgapur]
- Managed hiring drives for 30+ companies and coordinated placement logistics.
- Conducted 50+ mock interviews, boosting placement success rates.
#proj[Head – Corporate Communications, Centre for Cognitive Activities, NIT Durgapur]
- Led sponsorship & event operations, increasing participation & funding by 30%.
- Built corporate partnerships, enhancing brand visibility & engagement.
