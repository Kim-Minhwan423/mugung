        top_menu = WebDriverWait(driver, TIMEOUT).until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, "#divTopFrameHead > div:nth-child(2) > div:nth-child(2)")
            )
        )
        driver.execute_script("arguments[0].click();", top_menu)
        time.sleep(3)
        driver.switch_to.default_content()
        WebDriverWait(driver, TIMEOUT).until(
            EC.frame_to_be_available_and_switch_to_it("MyMenuFrm")
        )
        for _ in range(3):
            try:
                menu = WebDriverWait(driver, TIMEOUT).until(
                    EC.presence_of_element_located((By.ID, "sd3"))
                )
                driver.execute_script("arguments[0].scrollIntoView({block:'center'});", menu)
                time.sleep(0.3)
                driver.execute_script("arguments[0].click();", menu)
                break
            except:
                time.sleep(3)

        okpos_fn_search(driver)
        extract_daily_summary(driver, sheet_report)
        okpos_fn_search2(driver)
        process_inventory(driver, sheet_inventory)

    except Exception:
        traceback.print_exc()

    finally:
        if driver:
            driver.quit()


if __name__ == "__main__":
    main()

