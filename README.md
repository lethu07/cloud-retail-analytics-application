# Final Group Project: Data Science, Analytics & AI Using Cloud Computing

## Team Members

- Thu Le 
- Member 2 
- Member 3 

## Application URL

**Deployed Application:** To be updated

## Project Overview

The goal of this project is to build a cloud-based retail analytics application that helps businesses better understand their customers and shopping behavior.

## Dataset

This project uses the **Complete Retail Journey Sample Dataset**.

The dataset contains approximately 400 households and two years of anonymized retail transaction data from AnalyticsIQ.

For this project, we use only the last seven days of transaction data from August - December.

### Main Data Files

| File | Description |
|---|---|
| `400_household.csv` | Household demographics and loyalty information |
| `400_transactions.csv` | Transaction dates, basket numbers, spending, products, and quantities |
| `400_products.csv` | Product information, departments, commodities, and brand types |

### Current System Flow
```text
Filtered Retail CSVs (Last 7 days of Aug–Dec)
       │
       ▼
Azure SQL Database (`dbo.households`, `dbo.transactions`, `dbo.products`)
       │
       ▼
Flask Web Application (`src/app.py`) ──► User Auth, HSHD_10 View, Search, & CSV Upload
       │
       ▼
[Next Steps: ]
```

## Project Requirements

### Requirement 1: Machine Learning Overview and Customer Lifetime Value (CLV)

#### 1. Linear Regression

Linear Regression is a supervised learning model that predicts a numerical value by finding the relationship between input variables and an output. It is simple to understand and useful for identifying how different factors affect customer spending.

#### 2. Random Forest

Random Forest is a machine learning model that combines multiple decision trees to make predictions. It can identify complex relationships between customer information and spending behavior. It also helps reduce overfitting compared to using a single decision tree.

#### 3. Gradient Boosting

Gradient Boosting builds decision trees one at a time. Each new tree tries to correct the errors made by the previous trees. It can provide accurate predictions but may require more tuning to achieve good results.

#### Selected Model for predicting CLV: Random Forest Regression

**Question:** How can we predict which customers are likely to generate the most long-term revenue?

We selected Random Forest Regression.

We can use customer information and shopping history to predict future spending. Some useful features include:

- Total amount spent
- Number of transactions
- Average spending per transaction
- Number of products purchased
- Shopping frequency
- Household demographics
- Loyalty membership information

The model will learn patterns from historical shopping behavior and estimate how much a customer may spend in the future.

**Why Random Forest?**

Random Forest can handle different types of customer information and identify relationships that may not be linear. It also works well with numerical and categorical features after appropriate preprocessing.

Since customer shopping behavior can depend on several factors, Random Forest is a suitable choice for finding patterns and predicting future customer spending.

### Requirement 2: Web Server Setup

- Built a Flask web application (`src/app.py`) deployed on Azure App Service.
- Implemented secure user registration and account information (`username`, `email`, hashed `password`), login, and logout using Flask sessions and `werkzeug.security`.

### Requirement 3: Datastore and Data Loading

- Created Azure SQL Database and loaded the three core datasets (`400_households.csv`, `400_products.csv`, and `filtered_transactions.csv` filtered via `src/transaction_initial_filter.py` to the last 7 days of August–December).
- Created the `/hshd10` route (`src/templates/hshd10.html`) that joins all three tables on `HSHD_NUM` and `PRODUCT_NUM` and sorts results by `HSHD_NUM → BASKET_NUM → DATE → PRODUCT_NUM → DEPARTMENT → COMMODITY`.

### Requirement 4: Household Data Search

- Built an interactive search at `/search_hshd` (`src/templates/search_hshd.html`).
- Allows users to input any `HSHD_NUM`, executes SQL join, and renders the sorted results.

### Requirement 5: Data Upload Application

- Built a data upload at `/upload` (`src/templates/upload_r5.html`).
- Accepts new CSV files for `Households`, `Transactions`, and `Products`, cleans column whitespace and null values with Pandas, and updates (replaces) the cloud database tables.
- Confirms successful uploads via flash notifications and allows users to query the updated data using Requirement 4 search page.