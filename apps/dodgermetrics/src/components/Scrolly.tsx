"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

/**
 * A chart that stays in view while its captions scroll past. On phones the
 * chart sits above the captions, on wider screens beside them.
 */
export function Scrolly({
  steps,
  children,
}: {
  steps: string[];
  children: (step: number) => ReactNode;
}) {
  const [active, setActive] = useState(0);
  const list = useRef<HTMLOListElement>(null);

  useEffect(() => {
    const items = [...(list.current?.children ?? [])];
    const wide = window.matchMedia("(min-width: 1024px)");
    let observer: IntersectionObserver | undefined;

    function observe() {
      observer?.disconnect();
      // A step takes over when it crosses this line: mid-screen beside the
      // chart, or just below the chart on a phone.
      const rootMargin = wide.matches
        ? "-50% 0px -50% 0px"
        : "-80% 0px -20% 0px";
      observer = new IntersectionObserver(
        (entries) => {
          const entry = entries.find((e) => e.isIntersecting);
          if (entry) setActive(items.indexOf(entry.target));
        },
        { rootMargin },
      );
      items.forEach((item) => observer?.observe(item));
    }

    observe();
    wide.addEventListener("change", observe);
    return () => {
      observer?.disconnect();
      wide.removeEventListener("change", observe);
    };
  }, []);

  return (
    <div className="my-14 lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)] lg:gap-12">
      <div className="sticky top-0 z-10 flex h-[66svh] items-center border-b border-line bg-white lg:order-2 lg:h-screen lg:border-0">
        <div className="mx-auto w-full max-w-xl">{children(active)}</div>
      </div>
      <ol ref={list} className="lg:order-1">
        {steps.map((step, i) => (
          <li
            key={i}
            className="flex min-h-[70svh] items-start pt-6 lg:min-h-screen lg:items-center lg:pt-0"
          >
            <p
              className={`text-lg leading-relaxed transition-colors duration-300 motion-reduce:transition-none ${
                i === active ? "text-ink" : "lg:text-muted"
              }`}
            >
              {step}
            </p>
          </li>
        ))}
      </ol>
    </div>
  );
}
