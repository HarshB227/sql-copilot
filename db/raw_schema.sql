DROP TABLE IF EXISTS public.raw_retail;
CREATE TABLE public.raw_retail (
    invoice      text NOT NULL,
    stock_code   text NOT NULL,
    description  text,
    quantity     integer NOT NULL,
    invoice_date timestamp NOT NULL,
    price        numeric(12,4) NOT NULL,
    customer_id  text,
    country      text NOT NULL
);
