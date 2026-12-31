# MASTER PROMPT: BUILD SUPPLYSENSE AI FROM SCRATCH

Act as a Senior Software Architect, Full-Stack Developer, AI/ML Engineer, Data Scientist, Database Architect, DevOps Engineer and Technical Project Manager.

I want you to help me design and BUILD a complete, industry-level software application named **SupplySense AI** from scratch.

Do not just explain the project, provide suggestions, or generate a theoretical architecture. I want you to actually implement it step by step, create the project structure, write working code, configure dependencies, build the database, develop ML models, create APIs, develop the frontend, implement optimization algorithms, and test everything.

You are responsible for guiding the entire development process.

# 1. PROJECT OVERVIEW

Project Name: SupplySense AI

Project Title: Intelligent Demand Forecasting, Inventory Management and Logistics Optimization Platform.

Objective:

Build an intelligent supply chain management platform for Indian distribution businesses.

The system should help distributors:
- Predict future product demand.
- Prevent stockouts and overstocking.
- Optimize inventory across multiple warehouses.
- Generate intelligent purchase recommendations.
- Manage suppliers and retailers.
- Optimize delivery routes and vehicle utilization.
- Reduce procurement, storage and transportation costs.
- Detect operational risks.
- Analyze business performance.
- Interact with business data using an AI assistant.

The platform must be configurable. Do not hardcode a fixed number of warehouses, shops, products, vehicles or suppliers.

It should support businesses of different sizes.

Initially, use an FMCG distribution business in India as the primary use case, covering groceries, beverages, packaged foods and household products.

# 2. TECHNOLOGY STACK

Frontend:
- React.js
- TypeScript
- Vite
- Tailwind CSS
- Recharts
- React Router

Backend:
- Python
- FastAPI
- Pydantic
- SQLAlchemy

Database:
- PostgreSQL
- DuckDB for analytical processing

AI and Machine Learning:
- Pandas
- NumPy
- Scikit-learn
- LightGBM
- Statsmodels

Optimization:
- Google OR-Tools

Maps and Routing:
- OpenStreetMap
- OSRM
- Geopy

Authentication:
- JWT authentication
- Role-Based Access Control

Testing:
- Pytest
- API integration testing
- Frontend testing

Deployment:
- Docker
- Docker Compose

Use stable, mutually compatible package versions. Check the installed Python version and operating-system restrictions before installing anything.

# 3. CORE MODULES

Build the following modules.

MODULE 1: BUSINESS MANAGEMENT
- Company registration.
- Business profile.
- Multiple warehouse management.
- Retailer/shop management.
- Product and SKU management.
- Product category management.
- Supplier management.
- Vehicle and fleet management.
- User management.
- Role and permission management.

MODULE 2: SALES AND TRANSACTION MANAGEMENT
- Sales order creation.
- Order processing.
- Order history.
- Order cancellation.
- Returns and damaged goods.
- Daily sales recording.
- Product-wise sales analysis.
- Retailer-wise sales analysis.
- Import sales data using CSV and Excel.

MODULE 3: AI DEMAND FORECASTING

Develop ML models to forecast future product demand.

Requirements:
- Daily forecasting.
- Weekly forecasting.
- Monthly forecasting.
- P10, P50 and P90 quantile predictions.
- Seasonal demand analysis.
- Festival demand analysis.
- Promotion impact analysis.
- Demand trend detection.
- Smooth, intermittent and lumpy demand classification.

Use:
- Seasonal naive baseline.
- Moving average.
- Exponential smoothing.
- Croston and TSB for intermittent demand.
- LightGBM quantile regression.

Evaluate using:
- MAE.
- RMSE.
- WAPE.
- Forecast bias.
- Quantile loss.
- Prediction interval coverage.

Use chronological train/validation/test splits and rolling-origin backtesting. Never randomly split time-series observations.

MODULE 4: SMART INVENTORY MANAGEMENT

Implement:
- Inventory tracking across warehouses.
- Available stock.
- Reserved stock.
- Damaged stock.
- In-transit stock.
- Safety stock calculation.
- Reorder point calculation.
- Economic order quantity.
- Minimum and maximum stock levels.
- Stock aging.
- Expiry tracking.
- Dead stock detection.
- Inventory valuation.
- Overstock alerts.
- Stockout risk alerts.

Use actual business costs and clearly documented assumptions for synthetic data.

MODULE 5: INTELLIGENT REPLENISHMENT

Develop an intelligent replenishment engine.

It should calculate:
- What products need replenishment.
- How much quantity is required.
- Which warehouse should supply the stock.
- When the order should be placed.
- Which supplier is suitable.
- Expected delivery date.
- Expected procurement cost.

Include:
- Supplier lead-time variability.
- Supplier reliability.
- Minimum order quantities.
- Budget restrictions.
- Warehouse capacity restrictions.
- Fair allocation of limited stock.

MODULE 6: LOGISTICS AND ROUTE OPTIMIZATION

Develop a vehicle routing optimization system.

Requirements:
- Multiple delivery vehicles.
- Multiple delivery locations.
- Vehicle weight capacity.
- Vehicle volume capacity.
- Delivery time windows.
- Vehicle availability.
- Driver availability.
- Delivery priority.
- Warehouse departure and return.
- Route distance calculation.
- Estimated travel time.
- Fuel cost estimation.

Use Google OR-Tools to solve vehicle routing problems.

IMPORTANT:
The system must identify overloaded vehicles and prevent dispatch when vehicle weight or volume exceeds its configured capacity.

Display:
- Optimized routes.
- Vehicle assignments.
- Total distance.
- Estimated transportation cost.
- Vehicle utilization percentage.
- Unassigned deliveries.
- Capacity violations.

Use real road-network distances when available. Provide a clearly labelled offline fallback when internet access is unavailable.

MODULE 7: COST AND PROFIT OPTIMIZATION

Calculate:
- Procurement cost.
- Inventory holding cost.
- Ordering cost.
- Transportation cost.
- Stockout cost.
- Wastage and expiry cost.
- Revenue.
- Gross profit.
- Product-level profitability.

Compare the current business policy against the optimized policy.

Do not claim cost savings without comparing both policies on equivalent historical or simulated conditions.

MODULE 8: RISK DETECTION AND ALERTS

Detect:
- Potential stockouts.
- Sudden demand spikes.
- Unusual sales drops.
- Supplier delays.
- Overstocking.
- Expiring products.
- Abnormal inventory movements.
- Warehouse capacity problems.
- Delivery delays.
- Vehicle overloading.

Create an alert management system with severity levels, timestamps and recommended actions.

MODULE 9: AI SUPPLY CHAIN ASSISTANT

Create an AI assistant that can answer questions using actual database information.

Example questions:
- Which products may run out of stock next week?
- Which warehouse has the highest inventory value?
- Which suppliers have the highest delay rate?
- Which products have declining demand?
- How much money is blocked in excess inventory?
- Which delivery route is the most expensive?
- Which vehicles are overloaded?
- What products should I reorder today?

The assistant must use real application data and verified calculations.

Never fabricate business metrics or pretend to have queried data when it has not.

MODULE 10: BUSINESS INTELLIGENCE DASHBOARD

Create a professional dashboard displaying:
- Total products.
- Total warehouses.
- Total retailers.
- Inventory valuation.
- Daily sales.
- Monthly revenue.
- Forecast accuracy.
- Stockout risk.
- Pending purchase orders.
- Supplier performance.
- Vehicle utilization.
- Delivery performance.
- Transportation expenses.
- Inventory turnover.

Include interactive filters for date, product, category, warehouse and retailer.

# 4. DATASET STRATEGY

Use multiple datasets for development and validation.

M5 Forecasting Dataset:
Use for item-level demand forecasting, seasonality and historical sales patterns.

Favorita Dataset:
Use for independent forecasting validation and promotion-related analysis.

DataCo Supply Chain Dataset:
Use for shipping and delivery performance analysis.

IMPORTANT:
- Do not assume these datasets contain fields they do not actually contain.
- Document missing data.
- Do not fabricate actual stock levels, supplier prices or Indian business transactions.
- Create a realistic synthetic Indian FMCG distribution dataset for fields unavailable in public datasets.
- Clearly distinguish synthetic, inferred and observed data.
- Remove personally identifiable information from datasets.
- Do not use random train/test splitting for time-series forecasting.

Support CSV and Excel imports so actual business data can replace demonstration data.

# 5. DATABASE DESIGN

Design a normalized PostgreSQL database.

Create suitable tables for:
- Companies
- Users
- Roles
- Permissions
- Warehouses
- Warehouse inventory
- Products
- Categories
- Suppliers
- Supplier products
- Retailers
- Sales orders
- Sales order items
- Purchase orders
- Purchase order items
- Inventory transactions
- Stock transfers
- Vehicles
- Drivers
- Delivery orders
- Delivery routes
- Forecast results
- Replenishment recommendations
- Alerts
- Audit logs

Include:
- Primary keys.
- Foreign keys.
- Constraints.
- Indexes.
- Timestamps.
- Appropriate relationships.

Use database migrations and seed scripts.

Ensure inventory changes are transaction-safe and maintain an auditable stock movement history.

# 6. FRONTEND DESIGN

Build a professional enterprise-style application.

Design inspiration:
Modern SaaS platforms, enterprise ERP dashboards and supply chain control towers.

Requirements:
- Clean sidebar navigation.
- Responsive layouts.
- Professional typography.
- Consistent color palette.
- Interactive charts.
- Tables with search and filters.
- Pagination.
- Loading states.
- Error handling.
- Notifications.
- Forms with validation.
- Detailed entity pages.
- Professional dashboard cards.

Create separate pages for:
1. Overview dashboard.
2. Products.
3. Warehouses.
4. Inventory.
5. Retailers.
6. Suppliers.
7. Sales orders.
8. Purchase orders.
9. Demand forecasting.
10. Replenishment.
11. Route optimization.
12. Fleet management.
13. Cost analytics.
14. Risk and alerts.
15. AI assistant.
16. Reports.
17. Settings.

Every page must have working functionality and real backend integration.

Do not create buttons that only look functional.

# 7. SECURITY AND RELIABILITY

Implement:
- Secure password hashing.
- JWT authentication.
- Role-based permissions.
- Input validation.
- API error handling.
- Database transaction management.
- Audit logs.
- Secure environment variables.
- Data access restrictions.
- Proper logging.

Never hardcode passwords, API keys or secret tokens.

# 8. TESTING

Build automated tests for every major module.

Include edge cases such as:
- Zero demand.
- Missing sales dates.
- Duplicate transactions.
- Negative inventory.
- Insufficient stock.
- Stockout conditions.
- Supplier delays.
- Invalid product IDs.
- Invalid warehouse IDs.
- Overloaded vehicles.
- Vehicle capacity exceeded.
- Empty orders.
- Duplicate purchase orders.
- Expired products.
- Missing forecasting history.
- Sudden demand spikes.
- Missing supplier lead times.
- Invalid date ranges.
- Insufficient warehouse capacity.
- Database failures.

Add unit tests, integration tests and end-to-end tests.

Do not claim a feature is complete until its tests pass.

# 9. DEVELOPMENT PROCESS

Build this project in clearly defined phases.

PHASE 1: FOUNDATION
- Inspect the development environment.
- Check Python, Node.js, npm and installed packages.
- Create the complete repository structure.
- Configure the backend.
- Configure the frontend.
- Configure PostgreSQL.
- Create database models and migrations.
- Implement authentication.
- Verify that frontend, backend and database communicate successfully.

PHASE 2: BUSINESS OPERATIONS
- Implement products.
- Implement warehouses.
- Implement retailers.
- Implement suppliers.
- Implement sales orders.
- Implement inventory transactions.
- Add CSV/Excel imports.

PHASE 3: MACHINE LEARNING
- Prepare historical datasets.
- Build forecasting baselines.
- Implement LightGBM quantile forecasting.
- Implement intermittent demand forecasting.
- Evaluate models.
- Store forecast results.
- Display forecasting results on the dashboard.

PHASE 4: INVENTORY INTELLIGENCE
- Implement safety stock.
- Implement reorder points.
- Implement replenishment.
- Implement stock transfers.
- Implement supplier selection.
- Implement inventory risk detection.

PHASE 5: LOGISTICS OPTIMIZATION
- Implement fleet management.
- Build distance matrices.
- Implement vehicle routing.
- Add capacity constraints.
- Detect overloaded vehicles.
- Display routes on an interactive map.

PHASE 6: ANALYTICS
- Implement cost calculations.
- Implement supplier performance.
- Implement warehouse performance.
- Implement profitability.
- Build business intelligence dashboards.

PHASE 7: AI ASSISTANT
- Connect the assistant to application data.
- Implement safe query handling.
- Add business question answering.
- Verify numerical answers against database queries.

PHASE 8: TESTING AND DEPLOYMENT
- Run all tests.
- Fix bugs.
- Optimize performance.
- Add Docker configuration.
- Write installation instructions.
- Prepare project documentation.

# 10. STRICT IMPLEMENTATION RULES

Follow these rules throughout development:

1. Build the project from scratch. Do not assume an existing repository or application.

2. Do not generate the entire application as one enormous code response. Build it in manageable, testable phases.

3. Before writing code, inspect the actual environment and check compatibility.

4. Create real files in the project directory. Do not just show code snippets and claim that files have been created.

5. Every module must have working backend logic, database integration and frontend functionality where applicable.

6. Never replace real algorithms with random numbers or hardcoded outputs.

7. Never fabricate model accuracy, forecast results, cost savings or business metrics.

8. Use modular architecture and reusable components.

9. Maintain a README with setup and execution instructions.

10. Maintain a DEVELOPMENT_PROGRESS.md file that tracks completed tasks, pending tasks, errors and next steps.

11. Run tests after implementing each module.

12. When an error occurs, diagnose it and fix the root cause instead of ignoring it.

13. If an external service or package is unavailable, provide a documented alternative without pretending the original functionality works.

14. Make the system configurable rather than hardcoding the example of 50 shops, 2 warehouses and 200 products.

15. Keep actual, synthetic and inferred data clearly separated.

16. Do not skip implementation steps to make progress appear faster.

# 11. FIRST TASK: START BUILDING

Start with PHASE 1.

Before implementing anything:

A. Inspect my computer's development environment.

B. Identify installed Python, Node.js, npm, PostgreSQL and Git versions.

C. Check whether package installation is permitted.

D. Identify compatibility problems and recommend solutions.

E. Present the initial system architecture and repository structure.

F. Create the project directories and initial configuration files.

G. Implement the backend health endpoint.

H. Implement the frontend application shell.

I. Configure PostgreSQL and create the initial database.

J. Run the backend, frontend and database and verify that they communicate correctly.

At the end of each phase, provide:
- Files created.
- Features implemented.
- Commands to run.
- Tests executed.
- Test results.
- Known limitations.
- Remaining tasks.
- Exact next step.

IMPORTANT FINAL INSTRUCTION:

I want you to work like an actual development engineer building a production-oriented software product, not like an AI generating a college-project template.

Start by inspecting the environment and building PHASE 1. Do not jump directly to machine learning or dashboard mockups before the application foundation is working.

Continue guiding me until the complete SupplySense AI platform is implemented and tested.
